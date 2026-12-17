"""Au démarrage, des boutons inchangés ne sont pas renvoyés à la télécommande.

Chaque envoi supprime l'écran Home Assistant et le recrée sous un nouvel identifiant (relevé sur la
vraie télécommande) : le refaire à chaque redémarrage de Home Assistant était inutile.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant

from custom_components.smart_remote_rebirth.const import (
    CONF_ENTITIES,
    CONF_LAST_SYNC_FINGERPRINT,
    CONF_TRIGGER_RESYNC,
    CONF_WEBHOOK_SCREEN_NAME,
)
from tests.conftest import async_set_options
from tests.mock_remote import MockSmartRemoteServer


def _home_assistant_screen(remote: MockSmartRemoteServer) -> dict[str, Any]:
    return next(item for item in remote.carousel_order if item["id"].startswith("sevenhugs.control.webhooks:"))


async def _wait_sync(entry: ConfigEntry) -> None:
    if entry.runtime_data.sync_task is not None:
        await entry.runtime_data.sync_task


async def _expose_light(hass: HomeAssistant, entry: ConfigEntry) -> None:
    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Cuisine"})
    await async_set_options(hass, entry, **{CONF_ENTITIES: ["light.kitchen"]})
    await _wait_sync(entry)


async def _restart(hass: HomeAssistant, entry: ConfigEntry) -> None:
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await _wait_sync(entry)


async def test_restart_does_not_push_unchanged_buttons(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _expose_light(hass, loaded_entry)
    screen_id = _home_assistant_screen(remote)["id"]
    assert loaded_entry.data.get(CONF_LAST_SYNC_FINGERPRINT)
    remote.lua_steps_called.clear()

    await _restart(hass, loaded_entry)

    assert remote.lua_steps_called == []
    assert _home_assistant_screen(remote)["id"] == screen_id
    assert loaded_entry.runtime_data.injector.pending_resync is False


async def test_changed_buttons_are_pushed_again(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _expose_light(hass, loaded_entry)
    fingerprint = loaded_entry.data[CONF_LAST_SYNC_FINGERPRINT]
    remote.lua_steps_called.clear()

    hass.states.async_set("switch.fan", "off", {"friendly_name": "Ventilateur"})
    await async_set_options(hass, loaded_entry, **{CONF_ENTITIES: ["light.kitchen", "switch.fan"]})
    await _wait_sync(loaded_entry)

    assert "done" in remote.lua_steps_called
    assert loaded_entry.data[CONF_LAST_SYNC_FINGERPRINT] != fingerprint


async def test_new_screen_title_is_pushed_again(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _expose_light(hass, loaded_entry)
    remote.lua_steps_called.clear()

    await async_set_options(hass, loaded_entry, **{CONF_WEBHOOK_SCREEN_NAME: "Maison"})
    await _wait_sync(loaded_entry)

    assert "done" in remote.lua_steps_called
    assert _home_assistant_screen(remote)["name"] == "Maison"


async def test_missing_home_assistant_screen_is_pushed_again(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    """Télécommande réinitialisée ou écran supprimé à la main : les boutons sont renvoyés."""
    await _expose_light(hass, loaded_entry)
    remote.carousel_order = [
        item for item in remote.carousel_order if not item["id"].startswith("sevenhugs.control.webhooks:")
    ]
    remote.lua_steps_called.clear()

    await _restart(hass, loaded_entry)

    assert "done" in remote.lua_steps_called
    assert _home_assistant_screen(remote)


async def test_requested_resync_pushes_unchanged_buttons(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _expose_light(hass, loaded_entry)
    remote.lua_steps_called.clear()

    await async_set_options(hass, loaded_entry, **{CONF_TRIGGER_RESYNC: True})
    await _wait_sync(loaded_entry)

    assert "done" in remote.lua_steps_called


async def test_failed_push_forgets_the_last_sync(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    """Un envoi interrompu peut avoir supprimé l'écran : le démarrage suivant renvoie les boutons."""
    await _expose_light(hass, loaded_entry)
    remote.lua_setup_unavailable = True
    await async_set_options(hass, loaded_entry, **{CONF_TRIGGER_RESYNC: True})
    await _wait_sync(loaded_entry)
    assert CONF_LAST_SYNC_FINGERPRINT not in loaded_entry.data

    remote.lua_setup_unavailable = False
    remote.lua_steps_called.clear()
    await _restart(hass, loaded_entry)

    assert "done" in remote.lua_steps_called
    assert loaded_entry.data.get(CONF_LAST_SYNC_FINGERPRINT)


async def test_startup_push_waits_for_home_assistant_to_start(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    """Relevé sur la vraie télécommande : au démarrage, les entités des autres intégrations ne sont pas encore
    chargées ; un envoi immédiat prenait l'entity_id pour nom, et l'empreinte changeait à chaque démarrage."""
    await _expose_light(hass, loaded_entry)
    screen_id = _home_assistant_screen(remote)["id"]
    remote.lua_steps_called.clear()

    hass.set_state(CoreState.starting)
    hass.states.async_remove("light.kitchen")
    await _restart(hass, loaded_entry)
    assert remote.lua_steps_called == []

    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Cuisine"})
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    await _wait_sync(loaded_entry)

    assert remote.lua_steps_called == []
    assert _home_assistant_screen(remote)["id"] == screen_id


async def test_push_reason_is_logged(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer, caplog: Any
) -> None:
    await _expose_light(hass, loaded_entry)
    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Plafonnier"})
    caplog.clear()

    await _restart(hass, loaded_entry)

    assert "boutons, titre ou ordre modifiés" in caplog.text
