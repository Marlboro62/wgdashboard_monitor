"""Configuration, entités des peers (ajoutés en cours de route), clé API refusée, diagnostics."""
from __future__ import annotations

from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.wgdashboard_monitor.const import DOMAIN
from custom_components.wgdashboard_monitor.diagnostics import async_get_config_entry_diagnostics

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
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**DATA, "host": f" {HOST}/ "})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["host"] == HOST


async def test_config_flow_errors(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**DATA, "host": "wg.test"})
    assert result["errors"] == {"host": "invalid_host"}
    aioclient_mock.get(f"{HOST}/api/getWireguardConfigurations", status=401)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
    assert result["errors"] == {"base": "invalid_auth"}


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
    for secret in ("PRIVATEKEYSECRET", "PSKSECRET", "203.0.113.7", "10.0.0.2", "Phone", "secret"):
        assert secret not in caplog.text
    assert "1 peers, 1 connected" in caplog.text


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
