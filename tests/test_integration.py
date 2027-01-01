"""Configuration, entités des peers (ajoutés en cours de route), clé API refusée, diagnostics."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock, patch

import pytest

from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.wgdashboard_monitor.const import DOMAIN
from custom_components.wgdashboard_monitor.diagnostics import async_get_config_entry_diagnostics
from custom_components.wgdashboard_monitor.ssh_wg import (
    parse_uci_descriptions,
    parse_wg_dump,
    valid_interface,
)

HOST = "http://wg.test:10086"
INFO = f"{HOST}/api/getWireguardConfigurationInfo?configurationName=wg0"
DATA = {"host": HOST, "api_key": "secret", "config_name": "wg0", "verify_ssl": True}


def _peer(pid: str, name: str, status: str = "running", hs: str = "0:00:42") -> dict:
    return {"id": pid, "name": name, "status": status, "latest_handshake": hs, "endpoint": "203.0.113.7:51820",
            "allowed_ip": "10.0.0.2/32", "cumu_receive": 1.5, "cumu_sent": 0.25}


def _info(*peers: dict) -> dict:
    return {"status": True, "data": {"configurationPeers": list(peers)}}


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=f"{HOST}_wg0", title="WGDashboard (wg0)", data=DATA)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_config_flow(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(f"{HOST}/api/getWireguardConfigurations", json={"status": True, "data": []})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "wgdashboard"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**DATA, "host": f" {HOST}/ "})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["host"] == HOST
    assert result["data"]["source"] == "wgdashboard"


async def test_config_flow_errors(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "wgdashboard"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**DATA, "host": "wg.test"})
    assert result["errors"] == {"host": "invalid_host"}
    aioclient_mock.get(f"{HOST}/api/getWireguardConfigurations", status=401)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
    assert result["errors"] == {"base": "invalid_auth"}


def test_parse_wg_dump_and_uci() -> None:
    """`wg show dump` + UCI descriptions map onto the normalized peer model."""
    now = int(time.time())
    dump = "\n".join(
        [
            "PRIVKEY=\tSRVPUB=\t51820\toff",  # interface line (4 fields): skipped
            f"KEY1=\t(none)\t203.0.113.7:51820\t10.0.0.2/32\t{now}\t1000000000\t500000000\t25",
            "KEY2=\t(none)\t(none)\t10.0.0.3/32\t0\t0\t0\toff",  # never connected
        ]
    )
    uci = "\n".join(
        [
            "network.wg0=interface",
            "network.@wireguard_wg0[0]=wireguard_wg0",
            "network.@wireguard_wg0[0].public_key='KEY1='",
            "network.@wireguard_wg0[0].description='Phone'",
        ]
    )
    assert parse_uci_descriptions(uci) == {"KEY1=": "Phone"}

    peers = parse_wg_dump(dump, parse_uci_descriptions(uci))
    assert len(peers) == 2

    p1, p2 = peers
    assert p1["id"] == "KEY1=" and p1["name"] == "Phone" and p1["online"] is True
    assert (p1["total_receive_gb"], p1["total_sent_gb"]) == (1.0, 0.5)
    assert p1["endpoint"] == "203.0.113.7:51820" and p1["allowed_ips"] == "10.0.0.2/32"

    assert p2["id"] == "KEY2=" and p2["name"] == "KEY2=" and p2["online"] is False
    assert p2["last_handshake"] is None and p2["endpoint"] == ""


def test_valid_interface() -> None:
    assert valid_interface("wg0") and valid_interface("wg-home.1")
    assert not valid_interface("wg0; rm -rf /") and not valid_interface("wg 0")


async def test_openwrt_config_flow(hass: HomeAssistant) -> None:
    """Menu → OpenWrt step creates an entry with source=openwrt."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "openwrt"})

    # no password and no key -> missing_credentials
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"host": "192.168.1.1", "port": 22, "username": "root", "password": "", "ssh_key": "", "config_name": "wg0"},
    )
    assert result["errors"] == {"base": "missing_credentials"}

    # l'entrée créée démarre aussitôt : aucun vrai SSH pendant le test
    with (
        patch("custom_components.wgdashboard_monitor.OpenWRTClient") as setup_client,
        patch("custom_components.wgdashboard_monitor.config_flow.OpenWRTClient") as mock_client,
    ):
        setup_client.return_value.async_get_peers = AsyncMock(return_value=[])
        mock_client.return_value.async_test_connection = AsyncMock(return_value=True)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"host": "192.168.1.1", "port": 22, "username": "root", "password": "pw", "ssh_key": "", "config_name": "wg0"},
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["source"] == "openwrt"
    assert result["data"]["host"] == "192.168.1.1"


async def test_openwrt_source_entities(hass: HomeAssistant) -> None:
    """The OpenWrt (SSH) source feeds the same sensors as WGDashboard."""
    peers = [
        {
            "id": "KEY1=",
            "name": "Phone",
            "endpoint": "203.0.113.7:51820",
            "allowed_ips": "10.0.0.2/32",
            "last_handshake": datetime.now(timezone.utc),
            "total_receive_gb": 1.5,
            "total_sent_gb": 0.25,
            "online": True,
        }
    ]
    data = {
        "source": "openwrt",
        "host": "192.168.1.1",
        "port": 22,
        "username": "root",
        "password": "pw",
        "ssh_key": "",
        "config_name": "wg0",
    }
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="openwrt_192.168.1.1_22_wg0", title="WireGuard OpenWrt (wg0)", data=data
    )
    entry.add_to_hass(hass)
    with patch("custom_components.wgdashboard_monitor.OpenWRTClient") as mock_client:
        mock_client.return_value.async_get_peers = AsyncMock(return_value=peers)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    reg = er.async_get(hass)
    assert reg.async_get_entity_id("binary_sensor", DOMAIN, f"{entry.entry_id}_KEY1=_connected")
    count = hass.states.get(
        reg.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_connected_peers")
    )
    assert count.state == "1" and count.attributes["total_peers"] == 1


async def test_peers_and_new_peer(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(INFO, json=_info(_peer("AAA=", "Phone")))
    entry = await _setup(hass)
    reg = er.async_get(hass)
    assert reg.async_get_entity_id("binary_sensor", DOMAIN, f"{entry.entry_id}_AAA=_connected")
    count = hass.states.get(reg.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_connected_peers"))
    assert count.state == "1" and count.attributes["total_peers"] == 1

    # un peer ajouté dans WGDashboard après le démarrage reçoit ses entités
    aioclient_mock.clear_requests()
    aioclient_mock.get(INFO, json=_info(_peer("AAA=", "Phone"), _peer("BBB=", "Laptop", "stopped", "No Handshake")))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    new = reg.async_get_entity_id("binary_sensor", DOMAIN, f"{entry.entry_id}_BBB=_connected")
    assert new and hass.states.get(new).state == "off"


async def test_last_handshake_is_stable(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """La date ne bouge que pour une vraie connexion, pas avec l'âge de la durée lue (#7)."""
    start = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    clock = patch("custom_components.wgdashboard_monitor.coordinator.datetime", wraps=datetime)
    with clock as mock_dt:

        def at(seconds: int, hs: str) -> None:
            mock_dt.now.return_value = start + timedelta(seconds=seconds)
            aioclient_mock.clear_requests()
            aioclient_mock.get(INFO, json=_info(_peer("AAA=", "Phone", hs=hs)))

        at(0, "0:10:00")
        entry = await _setup(hass)
        sensor = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_AAA=_last_handshake")

        async def poll(seconds: int, hs: str) -> str:
            at(seconds, hs)
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
            return hass.states.get(sensor).state

        first = hass.states.get(sensor).state
        assert first == "2027-01-01T11:50:00+00:00"
        # durée rafraîchie toutes les 10 s, lue toutes les 15 s : écart de 5 s une fois sur deux
        assert await poll(15, "0:10:10") == first
        assert await poll(30, "0:10:30") == first
        assert await poll(45, "0:10:40") == first
        # durée figée (interface arrêtée)
        assert await poll(300, "0:10:40") == first
        # durée plus petite : nouvelle connexion
        new = await poll(315, "0:00:05")
        assert new == "2027-01-01T12:05:10+00:00"
        assert await poll(330, "0:00:15") == new
        # lectures manquées : durée plus grande, mais connexion plus récente
        assert await poll(3930, "0:01:00") == "2027-01-01T13:04:30+00:00"
        assert await poll(3945, "No Handshake") == "unknown"


async def test_data_includes_current_session(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Données = sessions précédentes (cumu_*) + session en cours (total_*), sans recul au redémarrage de WireGuard."""
    aioclient_mock.get(INFO, json=_info({**_peer("AAA=", "Phone"), "total_receive": 0.5, "total_sent": 0.125}))
    entry = await _setup(hass)
    reg = er.async_get(hass)

    def gb(direction: str) -> float:
        return float(hass.states.get(reg.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_AAA=_{direction}")).state)

    assert (gb("receive"), gb("sent")) == (2.0, 0.375)

    async def refresh(**counters: float) -> None:
        aioclient_mock.clear_requests()
        aioclient_mock.get(INFO, json=_info({**_peer("AAA=", "Phone"), **counters}))
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()

    # la session en cours avance alors que cumu_* ne bouge pas
    await refresh(total_receive=1.0, total_sent=0.25)
    assert (gb("receive"), gb("sent")) == (2.5, 0.5)
    # WireGuard redémarre : WGDashboard verse total_* dans cumu_* et remet total_* à 0
    await refresh(cumu_receive=2.5, cumu_sent=0.5, total_receive=0, total_sent=0)
    assert (gb("receive"), gb("sent")) == (2.5, 0.5)


async def test_rejected_api_key_starts_reauth(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(INFO, status=401)
    entry = MockConfigEntry(domain=DOMAIN, unique_id=f"{HOST}_wg0", data=DATA)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert any(f["context"]["source"] == "reauth" for f in hass.config_entries.flow.async_progress())


async def test_diagnostics_redacted(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(INFO, json=_info(_peer("AAA=", "Phone")))
    entry = await _setup(hass)
    text = str(await async_get_config_entry_diagnostics(hass, entry))
    for secret in ("secret", "wg.test", "AAA=", "203.0.113.7", "10.0.0.2", "Phone"):
        assert secret not in text


async def test_debug_log_has_no_secrets(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, caplog) -> None:
    peer = {**_peer("AAA=", "Phone"), "private_key": "PRIVATEKEYSECRET=", "preshared_key": "PSKSECRET="}
    aioclient_mock.get(INFO, json=_info(peer))
    caplog.set_level("DEBUG", logger="custom_components.wgdashboard_monitor")
    await _setup(hass)
    # journaux de l'intégration seulement : asyncio peut citer le nom de ce test
    logged = "\n".join(r.getMessage() for r in caplog.records if "wgdashboard_monitor" in r.name)
    for secret in ("PRIVATEKEYSECRET", "PSKSECRET", "203.0.113.7", "10.0.0.2", "Phone", "secret"):
        assert secret not in logged
    assert "1 peers, 1 connected" in logged


async def test_entity_names_follow_language(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Noms des entités dans la langue de Home Assistant, avec le nom du peer ; identifiants inchangés."""
    aioclient_mock.get(INFO, json=_info(_peer("AAA=", "Phone")))
    entry = await _setup(hass)
    reg = er.async_get(hass)
    conn_id = reg.async_get_entity_id("binary_sensor", DOMAIN, f"{entry.entry_id}_AAA=_connected")
    assert conn_id == "binary_sensor.wgdashboard_wg0_phone_connected"

    def name(domain: str, suffix: str) -> str:
        return hass.states.get(reg.async_get_entity_id(domain, DOMAIN, f"{entry.entry_id}_{suffix}")).attributes["friendly_name"]

    assert name("binary_sensor", "AAA=_connected") == "WGDashboard (wg0) Phone connected"

    # Home Assistant en français : noms traduits, identifiants des entités existantes conservés
    hass.config.language = "fr"
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert reg.async_get_entity_id("binary_sensor", DOMAIN, f"{entry.entry_id}_AAA=_connected") == conn_id
    assert name("binary_sensor", "AAA=_connected") == "WGDashboard (wg0) Phone connecté"
    assert name("sensor", "AAA=_receive") == "WGDashboard (wg0) Phone données reçues"
    assert name("sensor", "AAA=_sent") == "WGDashboard (wg0) Phone données envoyées"
    assert name("sensor", "AAA=_last_handshake") == "WGDashboard (wg0) Phone dernière connexion"
    assert name("sensor", "connected_peers") == "WGDashboard (wg0) Pairs connectés"

    # peer renommé dans WGDashboard
    aioclient_mock.clear_requests()
    aioclient_mock.get(INFO, json=_info(_peer("AAA=", "Téléphone")))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert name("binary_sensor", "AAA=_connected") == "WGDashboard (wg0) Téléphone connecté"


async def test_addresses_admin_only(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, hass_admin_user) -> None:
    """Adresses absentes de tous les états, données par la commande aux seuls administrateurs."""
    aioclient_mock.get(INFO, json=_info(_peer("AAA=", "Phone"), _peer("BBB=", "Laptop")))
    entry = await _setup(hass)
    states = str([(s.state, dict(s.attributes)) for s in hass.states.async_all()])
    assert "203.0.113.7" not in states and "10.0.0.2" not in states

    handler, _ = hass.data["websocket_api"]["wgdashboard_monitor/peers"]
    msg = {"id": 1, "type": "wgdashboard_monitor/peers"}
    with pytest.raises(Unauthorized):
        handler(hass, Mock(user=Mock(is_admin=False)), msg)

    connection = Mock(user=hass_admin_user)
    handler(hass, connection, msg)
    peers = connection.send_result.call_args[0][1]["peers"]
    assert peers["sensor.wgdashboard_wg0_phone_last_handshake"] == {
        "endpoint": "203.0.113.7:51820", "allowed_ips": "10.0.0.2/32"}
    assert len(peers) == 2

    assert await hass.config_entries.async_unload(entry.entry_id)
    handler(hass, connection, msg)
    assert connection.send_result.call_args[0][1] == {"peers": {}}
