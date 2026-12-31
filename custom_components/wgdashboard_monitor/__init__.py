"""The WGDashboard Monitor integration."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import WGDashboardClient
from .const import (
    CONF_API_KEY,
    CONF_CONFIG_NAME,
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SOURCE,
    CONF_SSH_KEY,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
    DEFAULT_CONFIG_NAME,
    DEFAULT_PORT,
    DEFAULT_SOURCE,
    DEFAULT_USERNAME,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    SOURCE_OPENWRT,
    WS_PEERS,
)
from .coordinator import WGDashboardCoordinator
from .ssh_wg import OpenWRTClient

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type WGDashboardConfigEntry = ConfigEntry[WGDashboardCoordinator]


@websocket_api.websocket_command({vol.Required("type"): WS_PEERS})
@websocket_api.require_admin
@callback
def ws_peers(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Addresses of every peer, keyed by its "last handshake" entity: administrators only."""
    registry = er.async_get(hass)
    peers: dict[str, dict[str, Any]] = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        for peer_id, peer in entry.runtime_data.data["peers"].items():
            entity_id = registry.async_get_entity_id(
                Platform.SENSOR, DOMAIN, f"{entry.entry_id}_{peer_id}_last_handshake"
            )
            if entity_id:
                peers[entity_id] = {"endpoint": peer["endpoint"], "allowed_ips": peer["allowed_ips"]}
    connection.send_result(msg["id"], {"peers": peers})


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the websocket command used by the card."""
    websocket_api.async_register_command(hass, ws_peers)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: WGDashboardConfigEntry) -> bool:
    """Set up WGDashboard Monitor from a config entry."""
    source = entry.data.get(CONF_SOURCE, DEFAULT_SOURCE)
    if source == SOURCE_OPENWRT:
        client: WGDashboardClient | OpenWRTClient = OpenWRTClient(
            entry.data[CONF_HOST],
            entry.data.get(CONF_PORT, DEFAULT_PORT),
            entry.data.get(CONF_USERNAME, DEFAULT_USERNAME),
            entry.data.get(CONF_PASSWORD) or None,
            entry.data.get(CONF_SSH_KEY) or None,
        )
    else:
        verify_ssl = entry.data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)
        client = WGDashboardClient(
            async_get_clientsession(hass, verify_ssl=verify_ssl),
            entry.data[CONF_HOST],
            entry.data[CONF_API_KEY],
            verify_ssl,
        )
    coordinator = WGDashboardCoordinator(
        hass, entry, client, entry.data.get(CONF_CONFIG_NAME, DEFAULT_CONFIG_NAME), source
    )
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: WGDashboardConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
