"""Parcours de configuration contre le vrai gestionnaire de flux de Home Assistant."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest

from custom_components.smart_remote_rebirth.const import DOMAIN
from tests.mock_remote import MockSmartRemoteServer


def _pair_session(hass: HomeAssistant, flow_id: str):
    """Session HTTP dédiée que le flux en cours a ouverte pour l'appairage."""
    return hass.config_entries.flow._progress[flow_id]._pair_session  # noqa: SLF001


async def _start_pairing(hass: HomeAssistant, remote: MockSmartRemoteServer) -> dict:
    """Saisit l'hôte puis lance l'appairage ; retourne le formulaire de saisie du PIN."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: remote.host, CONF_PORT: remote.port}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair_init"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair_pin"
    return result


async def test_user_flow_pairs_and_creates_entry(
    hass: HomeAssistant, remote: MockSmartRemoteServer, caplog: pytest.LogCaptureFixture
) -> None:
    result = await _start_pairing(hass, remote)
    pair_session = _pair_session(hass, result["flow_id"])
    assert pair_session is not None and not pair_session.closed

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "12345678"})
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
    result = await _start_pairing(hass, remote)

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "87654321"})

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair_pin"
    assert result["errors"] == {"base": "invalid_pin"}
    assert hass.config_entries.async_entries(DOMAIN) == []


async def test_abandoned_pairing_closes_its_http_session(
    hass: HomeAssistant, remote: MockSmartRemoteServer
) -> None:
    result = await _start_pairing(hass, remote)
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
