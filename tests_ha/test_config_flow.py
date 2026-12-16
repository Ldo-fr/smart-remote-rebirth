"""Parcours de configuration contre le vrai gestionnaire de flux de Home Assistant."""

from __future__ import annotations

from ipaddress import ip_address

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
import pytest

from custom_components.smart_remote_rebirth.const import CONF_CONTROLLER_ID, CONF_ENTITIES, DOMAIN
from custom_components.smart_remote_rebirth.webhook import async_get_webhook_id
from tests.mock_remote import MockSmartRemoteServer
from tests_ha.conftest import PIN, async_start_pairing


def _pair_session(hass: HomeAssistant, flow_id: str):
    """Session HTTP dédiée que le flux en cours a ouverte pour l'appairage."""
    return hass.config_entries.flow._progress[flow_id]._pair_session  # noqa: SLF001


async def test_user_flow_pairs_and_creates_entry(
    hass: HomeAssistant, remote: MockSmartRemoteServer, caplog: pytest.LogCaptureFixture
) -> None:
    result = await async_start_pairing(hass, remote)
    pair_session = _pair_session(hass, result["flow_id"])
    assert pair_session is not None and not pair_session.closed

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": PIN})
    await hass.async_block_till_done()

    assert pair_session.closed

    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.unique_id == remote.serial_number
    assert entry.data[CONF_HOST] == remote.host
    assert entry.state is config_entries.ConfigEntryState.LOADED

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is config_entries.ConfigEntryState.NOT_LOADED
    # Home Assistant neutralise et signale tout close() sur une session qu'il a créée
    assert "closes the Home Assistant aiohttp session" not in caplog.text


async def test_wrong_pin_shows_error_and_keeps_form(hass: HomeAssistant, remote: MockSmartRemoteServer) -> None:
    result = await async_start_pairing(hass, remote)

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "87654321"})

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair_pin"
    assert result["errors"] == {"base": "invalid_pin"}
    assert hass.config_entries.async_entries(DOMAIN) == []


async def test_abandoned_pairing_closes_its_http_session(
    hass: HomeAssistant, remote: MockSmartRemoteServer
) -> None:
    result = await async_start_pairing(hass, remote)
    pair_session = _pair_session(hass, result["flow_id"])

    # L'utilisateur ferme la boîte de dialogue au moment de saisir le PIN
    hass.config_entries.flow.async_abort(result["flow_id"])
    await hass.async_block_till_done()

    assert pair_session.closed


async def test_unreachable_host_shows_cannot_connect(
    hass: HomeAssistant, socket_enabled: None, unused_tcp_port: int
) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: unused_tcp_port}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


def _zeroconf_info(remote: MockSmartRemoteServer, port: int | None = None) -> ZeroconfServiceInfo:
    address = ip_address(remote.host)
    return ZeroconfServiceInfo(
        ip_address=address,
        ip_addresses=[address],
        port=port or remote.port,
        hostname="smart-remote.local.",
        type="_smart_remote._tcp.local.",
        name="smart remote._smart_remote._tcp.local.",
        properties={"sn": remote.serial_number, "id": remote.remote_id, "fw": "v0.76.4"},
    )


async def test_zeroconf_discovery_pairs_the_remote(hass: HomeAssistant, remote: MockSmartRemoteServer) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=_zeroconf_info(remote)
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "zeroconf_confirm"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "pair_init"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    # Format imprimé sur l'étiquette de la télécommande, avec tirets
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "123-45-678"})
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == remote.serial_number
    assert await hass.config_entries.async_unload(result["result"].entry_id)


async def test_zeroconf_updates_the_address_of_a_known_remote(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer, remote_new_port: int
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=_zeroconf_info(remote, remote_new_port)
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert loaded_entry.data[CONF_PORT] == remote_new_port
    assert loaded_entry.state is config_entries.ConfigEntryState.LOADED


async def test_manual_pairing_of_a_known_remote_is_aborted(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    result = await async_start_pairing(hass, remote)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": PIN})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert hass.config_entries.async_entries(DOMAIN) == [loaded_entry]


async def test_busy_remote_shows_remote_busy(hass: HomeAssistant, remote: MockSmartRemoteServer) -> None:
    remote.fail_pair_setup_m1 = "500"
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: remote.host, CONF_PORT: remote.port}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair_init"
    assert result["errors"] == {"base": "remote_busy"}


async def test_malformed_pin_is_rejected_without_contacting_the_remote(
    hass: HomeAssistant, remote: MockSmartRemoteServer
) -> None:
    result = await async_start_pairing(hass, remote)
    requests_before = remote.m3_verify_count

    for bad_pin in ("1234567", "12345678a9", "abc-de-fgh"):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": bad_pin})
        assert result["errors"] == {"base": "invalid_pin"}, bad_pin

    assert remote.m3_verify_count == requests_before
    hass.config_entries.flow.async_abort(result["flow_id"])
    await hass.async_block_till_done()


async def _start_reconfigure(hass: HomeAssistant, entry: ConfigEntry) -> dict:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    return result


async def test_reconfigure_changes_the_address_and_keeps_options_and_webhook(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote_new_port: int
) -> None:
    hass.config_entries.async_update_entry(loaded_entry, options={**loaded_entry.options, CONF_ENTITIES: ["light.a"]})
    await hass.async_block_till_done()
    webhook_id = async_get_webhook_id(loaded_entry)

    result = await _start_reconfigure(hass, loaded_entry)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: remote_new_port}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert loaded_entry.data[CONF_PORT] == remote_new_port
    assert loaded_entry.options[CONF_ENTITIES] == ["light.a"]
    assert async_get_webhook_id(loaded_entry) == webhook_id
    assert loaded_entry.state is config_entries.ConfigEntryState.LOADED


async def test_reconfigure_to_unreachable_host_keeps_the_entry(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer, unused_tcp_port: int
) -> None:
    result = await _start_reconfigure(hass, loaded_entry)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: unused_tcp_port}
    )

    assert result["errors"] == {"base": "cannot_connect"}
    assert loaded_entry.data[CONF_PORT] == remote.port


async def test_reconfigure_to_another_remote_is_refused(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer, remote_new_port: int
) -> None:
    # La télécommande à cette adresse répond, mais avec un autre numéro de série
    remote.serial_number = "ffffe048b48b260999"
    result = await _start_reconfigure(hass, loaded_entry)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: remote_new_port}
    )

    assert result["errors"] == {"base": "cannot_connect"}
    assert loaded_entry.data[CONF_PORT] == remote.port


async def test_reauth_pairs_again_and_keeps_options_and_webhook(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    hass.config_entries.async_update_entry(loaded_entry, options={**loaded_entry.options, CONF_ENTITIES: ["light.a"]})
    await hass.async_block_till_done()
    webhook_id = async_get_webhook_id(loaded_entry)
    old_controller = loaded_entry.data[CONF_CONTROLLER_ID]

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_REAUTH, "entry_id": loaded_entry.entry_id},
        data=dict(loaded_entry.data),
    )
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "pair_pin"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": PIN})
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert loaded_entry.data[CONF_CONTROLLER_ID] != old_controller
    assert loaded_entry.options[CONF_ENTITIES] == ["light.a"]
    assert async_get_webhook_id(loaded_entry) == webhook_id
    assert loaded_entry.state is config_entries.ConfigEntryState.LOADED


async def test_connection_lost_during_key_exchange_shows_pairing_failed(
    hass: HomeAssistant, remote: MockSmartRemoteServer
) -> None:
    result = await async_start_pairing(hass, remote)
    remote.fail_m5_disconnect = True

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": PIN})

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "pairing_failed"}
    assert hass.config_entries.async_entries(DOMAIN) == []
    hass.config_entries.flow.async_abort(result["flow_id"])
    await hass.async_block_till_done()
