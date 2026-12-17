"""Comportements observés sur une vraie télécommande (firmware v0.76.4), reproduits par le faux appareil."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
import pytest

from custom_components.smart_remote_rebirth.client import SmartRemoteRequestError
from custom_components.smart_remote_rebirth.const import CONF_ENTITIES, DOMAIN, SERVICE_SET_CAROUSEL_ORDER
from tests.conftest import async_set_options
from tests.mock_remote import MockSmartRemoteServer


def _backup_button(hass: HomeAssistant, entry: ConfigEntry) -> str:
    registry = er.async_get(hass)
    return next(
        e.entity_id
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.unique_id.endswith("backup_config")
    )


async def _press(hass: HomeAssistant, entity_id: str) -> None:
    await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)


def _storage_key(entry: ConfigEntry) -> str:
    return f"{DOMAIN}.{entry.entry_id}.config_backup"


async def test_carousel_change_names_the_active_configuration(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    """Sans config_id, la télécommande répond « Configurations mismatch » et rien ne change."""
    names = [item["name"] for item in remote.carousel_order]
    await hass.services.async_call(
        DOMAIN, SERVICE_SET_CAROUSEL_ORDER, {"items": list(reversed(names))}, blocking=True
    )

    assert remote.last_api_request_data["config_id"] == remote.config_id
    assert [item["name"] for item in remote.carousel_order] == list(reversed(names))


async def test_rejected_request_does_not_reconnect(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    """Un refus chiffré avec la clé de session prouve que la session est valide : pas de reconnexion."""
    client = loaded_entry.runtime_data.client
    handshakes = remote.m1_verify_count

    with pytest.raises(SmartRemoteRequestError) as rejection:
        await client.async_request("PATCH", "/api/settings", {"carousel_order": []})

    assert rejection.value.code == 2075406
    assert rejection.value.message == "Configurations mismatch"
    assert remote.m1_verify_count == handshakes
    assert remote.carousel_order  # rien n'a été modifié


async def test_backup_is_stored_and_survives_a_reload(
    hass: HomeAssistant,
    loaded_entry: ConfigEntry,
    remote: MockSmartRemoteServer,
    hass_storage: dict[str, Any],
) -> None:
    backup = _backup_button(hass, loaded_entry)
    await _press(hass, backup)
    await hass.async_block_till_done()

    stored = hass_storage[_storage_key(loaded_entry)]["data"]
    assert stored["config_id"] == remote.config_id
    assert stored["config_key"] == remote.config_key

    assert await hass.config_entries.async_reload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    attributes = hass.states.get(backup).attributes
    assert attributes["config_id"] == remote.config_id
    assert "config_key" not in attributes


async def test_backup_without_configuration_is_an_error(
    hass: HomeAssistant,
    loaded_entry: ConfigEntry,
    remote: MockSmartRemoteServer,
    hass_storage: dict[str, Any],
) -> None:
    remote.config_key = ""
    with pytest.raises(HomeAssistantError) as error:
        await _press(hass, _backup_button(hass, loaded_entry))

    assert error.value.translation_key == "backup_invalid"
    assert _storage_key(loaded_entry) not in hass_storage


async def test_backup_is_deleted_with_the_integration(
    hass: HomeAssistant,
    loaded_entry: ConfigEntry,
    remote: MockSmartRemoteServer,
    hass_storage: dict[str, Any],
) -> None:
    await _press(hass, _backup_button(hass, loaded_entry))
    await hass.async_block_till_done()
    assert _storage_key(loaded_entry) in hass_storage

    assert await hass.config_entries.async_remove(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert _storage_key(loaded_entry) not in hass_storage


def _screen(remote: MockSmartRemoteServer, prefix: str) -> dict[str, Any]:
    return next(item for item in remote.carousel_order if str(item["id"]).startswith(prefix))


async def test_webhook_screen_is_renamed_through_its_device(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    """La télécommande ignore les noms du carrousel : l'écran webhook est renommé par PUT /api/devices."""
    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Cuisine"})
    await async_set_options(hass, loaded_entry, **{CONF_ENTITIES: ["light.kitchen"]})

    screen = _screen(remote, "sevenhugs.control.webhooks:")
    assert screen["name"] == "Home Assistant"
    rename = remote.renamed_devices[-1]
    assert f"{rename['package_id']}:{rename['device_id']}" == screen["id"]
    # Comme l'application officielle : le DeviceInfo complet, seul le nom change
    assert rename["ui_package_id"] == "sevenhugs.ui.webhooks"


async def test_carousel_service_renames_a_screen(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await hass.async_block_till_done()
    tv = _screen(remote, "sevenhugs.control.infrared:osm_T3825")

    await hass.services.async_call(
        DOMAIN, SERVICE_SET_CAROUSEL_ORDER, {"items": [{"id": tv["id"], "name": "Télé du salon"}]}, blocking=True
    )

    assert _screen(remote, "sevenhugs.control.infrared:osm_T3825")["name"] == "Télé du salon"


async def test_unchanged_names_send_no_rename(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await hass.async_block_till_done()
    renames = len(remote.renamed_devices)
    names = [item["name"] for item in remote.carousel_order]

    await hass.services.async_call(DOMAIN, SERVICE_SET_CAROUSEL_ORDER, {"items": names}, blocking=True)

    assert len(remote.renamed_devices) == renames
