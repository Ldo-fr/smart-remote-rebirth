"""Erreurs du parcours d'appairage : chaque échec doit laisser l'utilisateur sur un formulaire lisible."""

from __future__ import annotations

from typing import Any

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.smart_remote_rebirth.client import (
    AsyncSmartRemoteClient,
    SmartRemoteConnectionError,
)
from custom_components.smart_remote_rebirth.config_flow import SmartRemoteConfigFlow
from custom_components.smart_remote_rebirth.const import CONF_SERIAL_NUMBER, DOMAIN
from tests.conftest import PIN, async_start_pairing, new_options_flow
from tests.mock_remote import MockSmartRemoteServer


def _raise(error: Exception):
    async def _fail(*args: Any, **kwargs: Any) -> Any:
        raise error

    return _fail


async def test_unexpected_probe_error_shows_cannot_connect(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(SmartRemoteConfigFlow, "_async_probe_host", _raise(RuntimeError("boom")))
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "192.0.2.1", CONF_PORT: 80}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (SmartRemoteConnectionError("remote busy"), "remote_busy"),
        (SmartRemoteConnectionError("read timeout"), "timeout_connect"),
        (SmartRemoteConnectionError("connection reset"), "cannot_connect"),
        (TimeoutError(), "timeout_connect"),
        (RuntimeError("boom"), "pairing_failed"),
    ],
)
async def test_pairing_start_errors(
    hass: HomeAssistant,
    remote: MockSmartRemoteServer,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    expected: str,
) -> None:
    monkeypatch.setattr(AsyncSmartRemoteClient, "async_pair_setup_m1", _raise(error))
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: remote.host, CONF_PORT: remote.port}
    )

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair_init"
    assert result["errors"] == {"base": expected}


@pytest.mark.parametrize("error", [SmartRemoteConnectionError("reset"), RuntimeError("boom")])
async def test_pin_step_errors_show_pairing_failed(
    hass: HomeAssistant,
    remote: MockSmartRemoteServer,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    result = await async_start_pairing(hass, remote)
    monkeypatch.setattr(AsyncSmartRemoteClient, "async_pair_setup_finish", _raise(error))

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": PIN})

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "pairing_failed"}
    hass.config_entries.flow.async_abort(result["flow_id"])
    await hass.async_block_till_done()


def _first_settings_call(monkeypatch: pytest.MonkeyPatch, reply: Any) -> None:
    """Remplace la première lecture de /api/settings (celle du flux), puis rend la main au client."""
    original = AsyncSmartRemoteClient.async_request
    state = {"done": False}

    async def fake_request(self: AsyncSmartRemoteClient, method: str, path: str, *args: Any, **kwargs: Any) -> Any:
        if path == "/api/settings" and not state["done"]:
            state["done"] = True
            if isinstance(reply, Exception):
                raise reply
            return reply
        return await original(self, method, path, *args, **kwargs)

    monkeypatch.setattr(AsyncSmartRemoteClient, "async_request", fake_request)


async def test_older_settings_shape_still_identifies_the_remote(
    hass: HomeAssistant, remote: MockSmartRemoteServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = await async_start_pairing(hass, remote)
    _first_settings_call(
        monkeypatch,
        {"serial_number": "SN-OLD", "mac_address": "aa:bb:cc:dd:ee:ff", "firmware_version": "0.70.0"},
    )

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": PIN})
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == "SN-OLD"


async def test_unreadable_settings_do_not_block_pairing(
    hass: HomeAssistant, remote: MockSmartRemoteServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = await async_start_pairing(hass, remote)
    _first_settings_call(monkeypatch, SmartRemoteConnectionError("asleep"))

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": PIN})
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_device_match_without_known_serial_or_when_unreachable(
    hass: HomeAssistant, socket_enabled: None, unused_tcp_port: int
) -> None:
    flow = SmartRemoteConfigFlow()
    flow.hass = hass

    no_serial = MockConfigEntry(domain=DOMAIN, data={})
    assert await flow._async_verify_device_match(no_serial, "127.0.0.1", unused_tcp_port) is True

    # Remote réinitialisée ou clés différentes : on ne refuse pas la nouvelle adresse
    with_serial = MockConfigEntry(domain=DOMAIN, data={CONF_SERIAL_NUMBER: "SN"})
    assert await flow._async_verify_device_match(with_serial, "127.0.0.1", unused_tcp_port) is True


BOSE = "sevenhugs.control.infrared:SOLO5_M3708_fff1980f"


def _screen_editor(hass: HomeAssistant, entry: config_entries.ConfigEntry):
    flow = new_options_flow(hass, entry)
    flow._selected_custom_device = BOSE  # noqa: SLF001
    flow._pending_options = dict(entry.options)  # noqa: SLF001
    return flow


def _select_options(form: dict, key: str) -> list[str]:
    for marker, validator in form["data_schema"].schema.items():
        if str(marker) == key:
            return [opt["value"] for opt in validator.config["options"]]
    raise KeyError(key)


async def test_screen_editor_falls_back_to_basic_commands(
    hass: HomeAssistant, loaded_entry: config_entries.ConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = loaded_entry.runtime_data.client
    monkeypatch.setattr(client, "async_get_device_commands", _raise(SmartRemoteConnectionError("asleep")))
    monkeypatch.setattr(client, "async_get_custom_ui", _raise(SmartRemoteConnectionError("asleep")))

    form = await _screen_editor(hass, loaded_entry).async_step_custom_ui(None)

    assert form["step_id"] == "custom_ui"
    assert "power" in _select_options(form, "top_key")


async def test_screen_editor_reads_the_current_layout(
    hass: HomeAssistant, loaded_entry: config_entries.ConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout = {
        "layout": {
            "top": {"controls": [{"touch": {"key": "input"}}]},
            "fragments": [{"screens": [
                "garbage",
                {"widgets": [
                    "garbage",
                    {"type": "navigation"},
                    {"type": "abcd"},
                    {"type": "button", "controls": [{"touch": {"key": "mute"}}]},
                ]},
            ]}],
        }
    }

    async def current_ui(component_id: str) -> dict:
        return layout

    monkeypatch.setattr(loaded_entry.runtime_data.client, "async_get_custom_ui", current_ui)

    form = await _screen_editor(hass, loaded_entry).async_step_custom_ui(None)

    defaults = {str(marker): marker.default() for marker in form["data_schema"].schema if hasattr(marker, "default")}
    assert defaults["top_key"] == "input"
    assert defaults["main_widget"] == "navigation"
    assert defaults["button_keys"] == ["mute"]


async def test_screen_editor_pushes_a_layout_without_the_current_one(
    hass: HomeAssistant,
    loaded_entry: config_entries.ConfigEntry,
    remote: MockSmartRemoteServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = loaded_entry.runtime_data.client
    monkeypatch.setattr(client, "async_get_device_commands", _raise(SmartRemoteConnectionError("x")))
    monkeypatch.setattr(client, "async_get_custom_ui", _raise(SmartRemoteConnectionError("x")))

    result = await _screen_editor(hass, loaded_entry).async_step_custom_ui(
        {"custom_ui_action": "customize", "main_widget": "none", "button_keys": ["mute"], "screen_title": "Bose SOLO5"}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert BOSE in remote.custom_ui_store


async def test_screen_editor_restores_the_factory_layout(
    hass: HomeAssistant, loaded_entry: config_entries.ConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    restored: list[str] = []

    async def restore(component_id: str) -> dict:
        restored.append(component_id)
        return {}

    monkeypatch.setattr(loaded_entry.runtime_data.client, "async_restore_custom_ui", restore)

    result = await _screen_editor(hass, loaded_entry).async_step_custom_ui(
        {"custom_ui_action": "restore", "screen_title": "Bose SOLO5"}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert restored == [BOSE]


async def test_screen_editor_reports_a_failed_push(
    hass: HomeAssistant, loaded_entry: config_entries.ConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        loaded_entry.runtime_data.client, "async_set_custom_ui", _raise(SmartRemoteConnectionError("asleep"))
    )

    result = await _screen_editor(hass, loaded_entry).async_step_custom_ui(
        {"custom_ui_action": "customize", "main_widget": "numpad", "screen_title": "Bose SOLO5"}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
