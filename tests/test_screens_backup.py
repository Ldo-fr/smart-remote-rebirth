"""Sauvegarde des écrans par le bouton, et leur restauration par le service restore_screens."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
import pytest

from custom_components.smart_remote_rebirth.client import SmartRemoteConnectionError
from custom_components.smart_remote_rebirth.const import (
    CONF_ENTITIES,
    CONF_WEBHOOK_SCREEN_NAME,
    DOMAIN,
    SERVICE_RESTORE_SCREENS,
    SERVICE_SET_CAROUSEL_ORDER,
)
from tests.conftest import async_set_options
from tests.mock_remote import MockSmartRemoteServer

PANASONIC = "sevenhugs.control.infrared:osm_T3825_31572c5c"
BOSE = "sevenhugs.control.infrared:SOLO5_M3708_fff1980f"


def _backup_button(hass: HomeAssistant, entry: ConfigEntry) -> str:
    registry = er.async_get(hass)
    return next(
        e.entity_id
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.unique_id.endswith("backup_config")
    )


async def _backup(hass: HomeAssistant, entry: ConfigEntry) -> str:
    button = _backup_button(hass, entry)
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    await hass.async_block_till_done()
    return button


async def _restore(hass: HomeAssistant) -> dict[str, Any]:
    response = await hass.services.async_call(
        DOMAIN, SERVICE_RESTORE_SCREENS, {}, blocking=True, return_response=True
    )
    assert isinstance(response, dict)
    return response


def _screens(remote: MockSmartRemoteServer) -> list[tuple[str, str, bool]]:
    return [(item["id"], item["name"], bool(item.get("hidden"))) for item in remote.carousel_order]


async def test_backup_stores_the_carousel(
    hass: HomeAssistant,
    loaded_entry: ConfigEntry,
    remote: MockSmartRemoteServer,
    hass_storage: dict[str, Any],
) -> None:
    button = await _backup(hass, loaded_entry)

    screens = hass_storage[f"{DOMAIN}.{loaded_entry.entry_id}.config_backup"]["data"]["screens"]
    assert [item["id"] for item in screens["carousel_order"]] == [item["id"] for item in remote.carousel_order]
    assert "custom_ui" not in screens

    attributes = hass.states.get(button).attributes
    assert attributes["screens"] == len(remote.carousel_order)
    assert "custom_layouts" not in attributes


async def test_restore_puts_back_order_names_and_visibility(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _backup(hass, loaded_entry)
    saved_screens = _screens(remote)

    # Mauvaise manipulation : écrans réordonnés, renommé, masqué
    await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_CAROUSEL_ORDER,
        {"items": [BOSE, {"id": PANASONIC, "name": "Télé", "hidden": True}]},
        blocking=True,
    )
    assert _screens(remote) != saved_screens

    response = await _restore(hass)

    assert _screens(remote) == saved_screens
    assert response["screens"] == len(saved_screens)
    assert "layouts" not in response
    assert response["missing"] == []
    assert response["saved_at"]


async def test_screens_deleted_since_the_backup_are_skipped(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer, caplog: pytest.LogCaptureFixture
) -> None:
    await _backup(hass, loaded_entry)
    remote.carousel_order = [item for item in remote.carousel_order if item["id"] != PANASONIC]

    response = await _restore(hass)

    assert response["missing"] == [PANASONIC]
    assert PANASONIC not in [item["id"] for item in remote.carousel_order]
    assert f"non restaurés : {PANASONIC}" in caplog.text


async def test_restore_needs_a_screen_backup(
    hass: HomeAssistant, loaded_entry: ConfigEntry, hass_storage: dict[str, Any]
) -> None:
    with pytest.raises(ServiceValidationError) as no_backup:
        await _restore(hass)
    assert no_backup.value.translation_key == "no_screens_backup"

    # Sauvegarde faite avant la sauvegarde des écrans : identité seule
    hass_storage[f"{DOMAIN}.{loaded_entry.entry_id}.config_backup"] = {
        "version": 1,
        "key": f"{DOMAIN}.{loaded_entry.entry_id}.config_backup",
        "data": {"saved_at": "2026-12-01T00:00:00+00:00", "config_id": "c", "config_name": "Home", "config_key": "k"},
    }
    with pytest.raises(ServiceValidationError) as old_backup:
        await _restore(hass)
    assert old_backup.value.translation_key == "no_screens_backup"


async def test_backup_from_0_11_with_grids_still_restores_the_carousel(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer, hass_storage: dict[str, Any]
) -> None:
    """Les grilles 6x12 des sauvegardes 0.11 sont ignorées ; le carrousel est restauré."""
    saved = [dict(item) for item in remote.carousel_order]
    hass_storage[f"{DOMAIN}.{loaded_entry.entry_id}.config_backup"] = {
        "version": 1,
        "key": f"{DOMAIN}.{loaded_entry.entry_id}.config_backup",
        "data": {
            "saved_at": "2026-12-01T00:00:00+00:00",
            "config_id": "c",
            "config_name": "Home",
            "config_key": "k",
            "screens": {"carousel_order": saved, "custom_ui": {BOSE: {"customized": True, "layout": {}}}},
        },
    }
    await hass.services.async_call(
        DOMAIN, SERVICE_SET_CAROUSEL_ORDER, {"items": [{"id": BOSE, "name": "Barre", "hidden": True}]}, blocking=True
    )

    response = await _restore(hass)

    assert _screens(remote) == [(item["id"], item["name"], bool(item.get("hidden"))) for item in saved]
    assert response["screens"] == len(saved)
    assert BOSE not in remote.custom_ui_store


async def test_restore_failure_is_translated(
    hass: HomeAssistant, loaded_entry: ConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _backup(hass, loaded_entry)

    async def asleep(screens: dict[str, Any]) -> dict[str, Any]:
        raise SmartRemoteConnectionError("asleep")

    monkeypatch.setattr(loaded_entry.runtime_data.client, "async_restore_screens", asleep)
    with pytest.raises(HomeAssistantError) as error:
        await _restore(hass)
    assert error.value.translation_key == "screens_restore_failed"
    assert "asleep" in str(error.value)


async def test_unreachable_remote_fails_the_backup(
    hass: HomeAssistant, loaded_entry: ConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def asleep() -> dict[str, Any]:
        raise SmartRemoteConnectionError("asleep")

    monkeypatch.setattr(loaded_entry.runtime_data.client, "async_export_screens", asleep)
    with pytest.raises(HomeAssistantError) as error:
        await _backup(hass, loaded_entry)
    assert error.value.translation_key == "backup_unreachable"


def _home_assistant_screen(remote: MockSmartRemoteServer) -> dict[str, Any]:
    return next(item for item in remote.carousel_order if item["id"].startswith("sevenhugs.control.webhooks:"))


async def test_restore_follows_the_recreated_home_assistant_screen(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    """Cas relevé sur la vraie télécommande : renommer l'écran Home Assistant le recrée sous un autre id."""
    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Cuisine"})
    await async_set_options(hass, loaded_entry, **{CONF_ENTITIES: ["light.kitchen"]})
    await _backup(hass, loaded_entry)
    saved = _home_assistant_screen(remote)
    saved_order = [item["id"] for item in remote.carousel_order]

    await async_set_options(hass, loaded_entry, **{CONF_WEBHOOK_SCREEN_NAME: "test"})
    await loaded_entry.runtime_data.sync_task
    recreated = _home_assistant_screen(remote)
    assert recreated["id"] != saved["id"]
    assert recreated["name"] == "test"

    response = await _restore(hass)
    await hass.async_block_till_done()

    assert response["missing"] == []
    assert _home_assistant_screen(remote)["name"] == saved["name"]
    assert [item["id"] for item in remote.carousel_order] == [
        recreated["id"] if item_id == saved["id"] else item_id for item_id in saved_order
    ]
    # Le réglage suit, sans recharger l'intégration : le prochain envoi des boutons garde le nom restauré
    assert loaded_entry.options[CONF_WEBHOOK_SCREEN_NAME] == saved["name"]
    assert loaded_entry.runtime_data.sync_task is None or loaded_entry.runtime_data.sync_task.done()
    assert _home_assistant_screen(remote)["id"] == recreated["id"]
