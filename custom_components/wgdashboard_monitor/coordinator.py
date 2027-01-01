"""Data update coordinator for WGDashboard Monitor."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import WGDashboardApiError, WGDashboardAuthError, WGDashboardClient
from .const import DEFAULT_SCAN_INTERVAL, DEFAULT_SOURCE, SOURCE_OPENWRT
from .ssh_wg import OpenWRTAuthError, OpenWRTClient, OpenWRTError

_LOGGER = logging.getLogger(__name__)

# Matches Python's str(timedelta) output, which is exactly what WGDashboard
# 4.3.x returns for `latest_handshake`, e.g. "0:01:29" or "1 day, 20:44:15".
_ELAPSED_RE = re.compile(r"(?:(\d+)\s+days?,\s*)?(\d+):(\d{2}):(\d{2})")

# WGDashboard refreshes the elapsed time every 10 s only, so "now - elapsed" moves
# by that much between polls. A larger gap is a real handshake, not jitter.
_HANDSHAKE_JITTER = timedelta(seconds=30)


def _find_peer_list(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Try a few known WGDashboard response shapes to find the peer list."""
    data = payload.get("data", payload)

    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("configurationPeers", "Peers", "peers"):
            if isinstance(data.get(key), list):
                return data[key]
    return []


def _peer_field(peer: dict[str, Any], *names: str, default: Any = None) -> Any:
    for name in names:
        if name in peer:
            return peer[name]
    return default


def _stable_handshake(
    elapsed: timedelta | None,
    previous: tuple[timedelta, datetime] | None,
    now: datetime,
) -> datetime | None:
    """Date of the last handshake, unchanged as long as there was no new one."""
    if elapsed is None:
        return None
    measured = now - elapsed
    if previous is None:
        return measured
    previous_elapsed, previous_handshake = previous
    if elapsed == previous_elapsed:  # value not refreshed by WGDashboard
        return previous_handshake
    # A smaller elapsed time is always a new handshake. A larger one can be too, when
    # polls were missed in between: the date has then moved by more than the jitter.
    if elapsed > previous_elapsed and abs(measured - previous_handshake) <= _HANDSHAKE_JITTER:
        return previous_handshake
    return measured


def _normalize_peer(
    peer: dict[str, Any], handshakes: dict[str, tuple[timedelta, datetime]]
) -> dict[str, Any]:
    """Map a raw WGDashboard peer dict (v4.3.x shape) onto a stable set of fields.

    `handshakes` holds the elapsed time and date of the previous poll, by peer; it is updated here.
    """
    name = _peer_field(peer, "name", "Name", default="")
    peer_id = _peer_field(peer, "id", "public_key", "PublicKey", default=name or "unknown")
    last_handshake_raw = _peer_field(peer, "latest_handshake", "LatestHandshake")
    endpoint = _peer_field(peer, "endpoint", "Endpoint", default="")
    status = _peer_field(peer, "status", "Status")
    # WGDashboard keeps two counters per peer: total_* is the current WireGuard
    # session, cumu_* the previous ones (total_* is moved there when WireGuard
    # resets its counters). The lifetime total is their sum, as WGDashboard
    # itself computes it; it keeps increasing across WireGuard restarts.
    total_receive = _to_float(peer.get("cumu_receive")) + _to_float(peer.get("total_receive"))
    total_sent = _to_float(peer.get("cumu_sent")) + _to_float(peer.get("total_sent"))
    allowed_ips = _peer_field(peer, "allowed_ip", "AllowedIPs", default="")

    elapsed = _parse_elapsed(last_handshake_raw)
    last_handshake = _stable_handshake(
        elapsed, handshakes.get(str(peer_id)), datetime.now(timezone.utc)
    )
    if elapsed is None or last_handshake is None:
        handshakes.pop(str(peer_id), None)
    else:
        handshakes[str(peer_id)] = (elapsed, last_handshake)

    if isinstance(status, str):
        online = status.strip().lower() == "running"
    elif isinstance(status, bool):
        online = status
    else:
        online = last_handshake is not None

    return {
        "id": str(peer_id),
        "name": name or str(peer_id)[:8],
        "endpoint": endpoint,
        "allowed_ips": allowed_ips,
        "last_handshake": last_handshake,
        "total_receive_gb": total_receive,
        "total_sent_gb": total_sent,
        "online": online,
    }


def _to_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _parse_elapsed(value: Any) -> timedelta | None:
    """Turn a WGDashboard 'time since last handshake' string into a duration.

    WGDashboard returns an elapsed-time string (Python's str(timedelta)
    format), e.g. "0:01:29" or "1 day, 20:44:15", or the literal
    "No Handshake" when the peer has never connected.
    """
    if not value or not isinstance(value, str):
        return None
    if value.strip().lower() in ("no handshake", "(none)", "none", ""):
        return None

    match = _ELAPSED_RE.search(value)
    if not match:
        return None

    days, hours, minutes, seconds = match.groups()
    return timedelta(
        days=int(days or 0),
        hours=int(hours),
        minutes=int(minutes),
        seconds=int(seconds),
    )


class WGDashboardCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls WGDashboard and exposes normalized peer data."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: WGDashboardClient | OpenWRTClient,
        config_name: str,
        source: str = DEFAULT_SOURCE,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="WGDashboard Monitor",
            update_interval=timedelta(seconds=DEFAULT_SCAN_INTERVAL),
        )
        self._client = client
        self._config_name = config_name
        self._source = source
        self._handshakes: dict[str, tuple[timedelta, datetime]] = {}

    async def _async_update_data(self) -> dict[str, Any]:
        if self._source == SOURCE_OPENWRT:
            peers_list = await self._fetch_openwrt()
        else:
            peers_list = await self._fetch_wgdashboard()
        peers = {p["id"]: p for p in peers_list}
        # Jamais la réponse brute : elle contient les clés publiques, endpoints et IP des peers.
        # Seuls les compteurs sont journalisés.
        _LOGGER.debug(
            "WireGuard %s (%s): %d peers, %d connected",
            self._config_name,
            self._source,
            len(peers),
            sum(1 for p in peers.values() if p["online"]),
        )

        return {
            "config_name": self._config_name,
            "peers": peers,
            "total_peers": len(peers),
            "connected_peers": sum(1 for p in peers.values() if p["online"]),
        }

    async def _fetch_wgdashboard(self) -> list[dict[str, Any]]:
        try:
            payload = await self._client.async_get_configuration_info(self._config_name)
        except WGDashboardAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except WGDashboardApiError as err:
            raise UpdateFailed(str(err)) from err
        peers_raw = _find_peer_list(payload)
        # Noms des champs reçus (sans valeurs) pour diagnostiquer la forme JSON de WGDashboard.
        _LOGGER.debug(
            "WGDashboard peer fields: %s",
            sorted({str(k) for raw in peers_raw if isinstance(raw, dict) for k in raw}),
        )
        return [_normalize_peer(p, self._handshakes) for p in peers_raw]

    async def _fetch_openwrt(self) -> list[dict[str, Any]]:
        try:
            return await self._client.async_get_peers(self._config_name)
        except OpenWRTAuthError as err:
            # Pas de flux de ré-auth pour le SSH : on remonte un échec normal.
            raise UpdateFailed(f"SSH authentication failed: {err}") from err
        except OpenWRTError as err:
            raise UpdateFailed(str(err)) from err

