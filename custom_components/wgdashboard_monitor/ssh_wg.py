"""Read WireGuard state directly from an OpenWrt router over SSH.

No WGDashboard is needed: the integration runs `wg show <interface> dump`
on the router and maps the output onto the same normalized peer model the
WGDashboard source produces. Friendly names come from the `description`
field of each peer in OpenWrt's UCI network config (what you type in LuCI),
with a fallback to the start of the public key.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone
from typing import Any

import asyncssh

from .const import HANDSHAKE_TIMEOUT_SECONDS

_LOGGER = logging.getLogger(__name__)

SSH_TIMEOUT = 20  # seconds for the whole connect + command
_MARKER = "===WGDASHBOARD_MONITOR_UCI==="
# Bytes -> gigabytes (decimal, matching Home Assistant's UnitOfInformation.GIGABYTES)
_BYTES_PER_GB = 1_000_000_000
# A valid WireGuard interface name, used unquoted in the SSH command line.
_INTERFACE_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
# `uci show network` line: network.<section>.<option>=<value>
_UCI_RE = re.compile(r"^network\.([^.=]+)\.(\w+)=(.*)$")

# "(none)" is what `wg` prints for a missing endpoint or allowed-ips.
_NONE_VALUES = {"", "(none)", "off"}


class OpenWRTError(Exception):
    """Raised when the router can't be reached or the command fails."""


class OpenWRTAuthError(OpenWRTError):
    """Raised when SSH authentication is refused."""


def valid_interface(interface: str) -> bool:
    """Reject anything that isn't a plain interface name (command-injection safe)."""
    return bool(_INTERFACE_RE.match(interface))


def _clean(value: str) -> str:
    value = value.strip()
    return "" if value in _NONE_VALUES else value


def parse_uci_descriptions(uci_output: str) -> dict[str, str]:
    """Map each peer's public key to its UCI `description` (its LuCI name)."""
    sections: dict[str, dict[str, str]] = {}
    for line in uci_output.splitlines():
        match = _UCI_RE.match(line.strip())
        if not match:
            continue
        section, option, value = match.groups()
        if option in ("public_key", "description"):
            sections.setdefault(section, {})[option] = value.strip().strip("'\"")
    return {
        section["public_key"]: section["description"]
        for section in sections.values()
        if section.get("public_key") and section.get("description")
    }


def parse_wg_dump(dump: str, names: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Turn `wg show <iface> dump` output into normalized peer dicts.

    Peer lines are tab-separated:
        public-key  preshared-key  endpoint  allowed-ips
        latest-handshake(epoch)  transfer-rx(bytes)  transfer-tx(bytes)  keepalive
    The first line describes the interface itself (4 fields) and is skipped.
    """
    names = names or {}
    now = datetime.now(timezone.utc)
    peers: list[dict[str, Any]] = []

    for line in dump.splitlines():
        fields = line.split("\t")
        if len(fields) < 8:
            continue  # interface line (4 fields) or noise

        public_key = fields[0].strip()
        if not public_key:
            continue
        endpoint = _clean(fields[2])
        allowed_ips = _clean(fields[3])

        handshake_epoch = _to_int(fields[4])
        last_handshake = (
            datetime.fromtimestamp(handshake_epoch, tz=timezone.utc)
            if handshake_epoch > 0
            else None
        )
        online = (
            last_handshake is not None
            and (now - last_handshake).total_seconds() < HANDSHAKE_TIMEOUT_SECONDS
        )

        peers.append(
            {
                "id": public_key,
                "name": names.get(public_key) or public_key[:8],
                "endpoint": endpoint,
                "allowed_ips": allowed_ips,
                "last_handshake": last_handshake,
                "total_receive_gb": _to_int(fields[5]) / _BYTES_PER_GB,
                "total_sent_gb": _to_int(fields[6]) / _BYTES_PER_GB,
                "online": online,
            }
        )
    return peers


def _to_int(value: Any) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0


class OpenWRTClient:
    """Runs `wg show` on an OpenWrt router over SSH and returns normalized peers."""

    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str | None = None,
        private_key: str | None = None,
    ) -> None:
        self._host = host.strip()
        self._port = port
        self._username = username
        self._password = password or None
        self._private_key = private_key or None

    def _client_keys(self) -> list[Any] | None:
        if not self._private_key:
            return None
        try:
            return [asyncssh.import_private_key(self._private_key)]
        except (asyncssh.KeyImportError, ValueError) as err:
            raise OpenWRTAuthError(f"Invalid SSH private key: {err}") from err

    async def _run(self, command: str) -> str:
        client_keys = self._client_keys()
        try:
            async with asyncio.timeout(SSH_TIMEOUT):
                async with asyncssh.connect(
                    self._host,
                    port=self._port,
                    username=self._username,
                    password=self._password,
                    client_keys=client_keys,
                    known_hosts=None,  # LAN device: host key pinning is impractical here
                ) as conn:
                    result = await conn.run(command, check=False)
        except asyncssh.PermissionDenied as err:
            raise OpenWRTAuthError("SSH authentication refused") from err
        except (OSError, asyncssh.Error, asyncio.TimeoutError) as err:
            raise OpenWRTError(f"Cannot reach the router over SSH: {err}") from err
        return result.stdout or ""

    async def _fetch(self, interface: str) -> tuple[str, str]:
        if not valid_interface(interface):
            raise OpenWRTError(f"Invalid interface name: {interface!r}")
        output = await self._run(
            f"wg show {interface} dump; echo '{_MARKER}'; uci -q show network"
        )
        dump, _, uci = output.partition(_MARKER)
        if not dump.strip():
            raise OpenWRTError(
                f"No output from 'wg show {interface}': is WireGuard running on this interface?"
            )
        return dump, uci

    async def async_test_connection(self, interface: str) -> bool:
        """Used by the config flow to validate the SSH access and interface."""
        await self._fetch(interface)
        return True

    async def async_get_peers(self, interface: str) -> list[dict[str, Any]]:
        """Normalized peer list, ready for the coordinator."""
        dump, uci = await self._fetch(interface)
        return parse_wg_dump(dump, parse_uci_descriptions(uci))
