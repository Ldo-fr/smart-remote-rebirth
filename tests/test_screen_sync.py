"""Envoi des écrans Home Assistant vers la télécommande, écran par écran.

Chaque écran est un appareil Webhooks ; renvoyer ses boutons crée un nouvel appareil (relevé sur la
vraie télécommande). Seuls les écrans modifiés sont donc renvoyés : au démarrage, des boutons inchangés
ne le sont pas.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant

from custom_components.smart_remote_rebirth.const import (
    CONF_CAROUSEL_ORDER,
    CONF_ENTITIES,
    CONF_PUSHED_SCREENS,
    CONF_SCREENS,
    CONF_TRIGGER_RESYNC,
    CONF_WEBHOOK_SCREEN_NAME,
)
from tests.conftest import async_set_options, screens_option
from tests.mock_remote import MockSmartRemoteServer

WEBHOOKS = "sevenhugs.control.webhooks:"
PANASONIC = "sevenhugs.control.infrared:osm_T3825_31572c5c"
BOSE = "sevenhugs.control.infrared:SOLO5_M3708_fff1980f"
LIVING = {"id": "living", "name": "Salon", "entities": ["light.kitchen"]}
BEDROOM = {"id": "bedroom", "name": "Chambre", "entities": ["switch.fan"]}


def _ha_screens(remote: MockSmartRemoteServer) -> list[dict[str, Any]]:
    return [item for item in remote.carousel_order if item["id"].startswith(WEBHOOKS)]


def _pushes(remote: MockSmartRemoteServer) -> int:
    return remote.lua_steps_called.count("done")


async def _wait_sync(entry: ConfigEntry) -> None:
    if entry.runtime_data.sync_task is not None:
        await entry.runtime_data.sync_task


async def _set(hass: HomeAssistant, entry: ConfigEntry, **options: Any) -> None:
    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Cuisine"})
    hass.states.async_set("switch.fan", "off", {"friendly_name": "Ventilateur"})
    await async_set_options(hass, entry, **options)
    await _wait_sync(entry)


async def _restart(hass: HomeAssistant, entry: ConfigEntry) -> None:
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await _wait_sync(entry)


async def test_each_screen_becomes_a_named_device_first_in_the_carousel(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _set(hass, loaded_entry, **{CONF_SCREENS: [LIVING, BEDROOM]})

    assert [item["name"] for item in remote.carousel_order] == ["Salon", "Chambre", "Panasonic TV", "Bose SOLO5"]
    pushed = loaded_entry.data[CONF_PUSHED_SCREENS]
    assert {pushed["living"]["device"], pushed["bedroom"]["device"]} == {s["id"] for s in _ha_screens(remote)}
    assert [b["name"] for b in remote.lua_webhook_buttons][-2:] == ["Cuisine", "Ventilateur"]
    assert loaded_entry.runtime_data.injector.pending_resync is False


async def test_restart_does_not_push_unchanged_screens(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _set(hass, loaded_entry, **{CONF_SCREENS: [LIVING, BEDROOM]})
    devices = [s["id"] for s in _ha_screens(remote)]
    remote.lua_steps_called.clear()

    await _restart(hass, loaded_entry)

    assert remote.lua_steps_called == []
    assert [s["id"] for s in _ha_screens(remote)] == devices


async def test_only_the_changed_screen_is_pushed_again(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _set(hass, loaded_entry, **{CONF_SCREENS: [LIVING, BEDROOM]})
    bedroom_device = loaded_entry.data[CONF_PUSHED_SCREENS]["bedroom"]["device"]
    living_device = loaded_entry.data[CONF_PUSHED_SCREENS]["living"]["device"]
    remote.lua_steps_called.clear()

    await _set(hass, loaded_entry, **{CONF_SCREENS: [{**LIVING, "entities": ["light.kitchen", "switch.fan"]}, BEDROOM]})

    assert _pushes(remote) == 1
    pushed = loaded_entry.data[CONF_PUSHED_SCREENS]
    assert pushed["bedroom"]["device"] == bedroom_device
    assert pushed["living"]["device"] != living_device
    # L'ancien appareil est supprimé, le nouveau garde sa place et son nom
    assert [item["name"] for item in remote.carousel_order][:2] == ["Salon", "Chambre"]
    assert living_device not in [item["id"] for item in remote.carousel_order]


async def test_renaming_a_screen_does_not_push_its_buttons(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _set(hass, loaded_entry, **{CONF_SCREENS: [LIVING]})
    remote.lua_steps_called.clear()

    await _set(hass, loaded_entry, **{CONF_SCREENS: [{**LIVING, "name": "Séjour"}]})

    assert remote.lua_steps_called == []
    assert _ha_screens(remote)[0]["name"] == "Séjour"


async def test_saved_order_places_the_screens(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _set(hass, loaded_entry, **{CONF_SCREENS: [LIVING, BEDROOM]})
    remote.lua_steps_called.clear()

    await _set(
        hass, loaded_entry, **{CONF_CAROUSEL_ORDER: [PANASONIC, "home_assistant:bedroom", BOSE, "home_assistant:living"]}
    )

    assert remote.lua_steps_called == []
    assert [item["name"] for item in remote.carousel_order] == ["Panasonic TV", "Chambre", "Bose SOLO5", "Salon"]


async def test_deleted_or_emptied_screens_leave_the_remote(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _set(hass, loaded_entry, **{CONF_SCREENS: [LIVING, BEDROOM]})

    await _set(hass, loaded_entry, **{CONF_SCREENS: [{**LIVING, "entities": []}]})

    assert _ha_screens(remote) == []
    assert loaded_entry.data[CONF_PUSHED_SCREENS] == {}


async def test_missing_screen_is_pushed_again(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    """Télécommande réinitialisée ou écran supprimé à la main : l'écran est renvoyé."""
    await _set(hass, loaded_entry, **screens_option(["light.kitchen"]))
    remote.carousel_order = [item for item in remote.carousel_order if not item["id"].startswith(WEBHOOKS)]
    remote.lua_steps_called.clear()

    await _restart(hass, loaded_entry)

    assert _pushes(remote) == 1
    assert len(_ha_screens(remote)) == 1


async def test_webhooks_device_of_no_screen_is_deleted(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _set(hass, loaded_entry, **screens_option(["light.kitchen"]))
    remote.carousel_order.append({"id": f"{WEBHOOKS}stray", "name": "Webhooks", "category": "services"})

    await _restart(hass, loaded_entry)

    assert f"{WEBHOOKS}stray" not in [item["id"] for item in remote.carousel_order]
    assert len(_ha_screens(remote)) == 1


async def test_requested_resync_pushes_every_screen(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _set(hass, loaded_entry, **{CONF_SCREENS: [LIVING, BEDROOM]})
    remote.lua_steps_called.clear()

    await _set(hass, loaded_entry, **{CONF_TRIGGER_RESYNC: True})

    assert _pushes(remote) == 2
    assert len(_ha_screens(remote)) == 2
    assert loaded_entry.options[CONF_TRIGGER_RESYNC] is False


async def test_failed_push_is_retried_at_the_next_start(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    remote.lua_setup_unavailable = True
    await _set(hass, loaded_entry, **screens_option(["light.kitchen"]))
    assert loaded_entry.runtime_data.injector.pending_resync is True
    assert CONF_PUSHED_SCREENS not in loaded_entry.data or loaded_entry.data[CONF_PUSHED_SCREENS] == {}

    remote.lua_setup_unavailable = False
    remote.lua_steps_called.clear()
    await _restart(hass, loaded_entry)

    assert _pushes(remote) == 1
    assert loaded_entry.runtime_data.injector.pending_resync is False


async def test_startup_push_waits_for_home_assistant_to_start(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    """Relevé sur la vraie télécommande : au démarrage, les entités des autres intégrations ne sont pas encore
    chargées ; un envoi immédiat prenait l'entity_id pour nom, et l'empreinte changeait à chaque démarrage."""
    await _set(hass, loaded_entry, **screens_option(["light.kitchen"]))
    device = _ha_screens(remote)[0]["id"]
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
    assert _ha_screens(remote)[0]["id"] == device


async def test_push_reason_is_logged(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer, caplog: Any
) -> None:
    await _set(hass, loaded_entry, **screens_option(["light.kitchen"]))
    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Plafonnier"})
    caplog.clear()

    await _restart(hass, loaded_entry)

    assert "boutons modifiés" in caplog.text


async def test_entry_from_0_12_gets_one_screen_and_replaces_its_device(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    """L'unique écran Home Assistant d'avant la 0.13 devient le premier de la liste, épinglé en tête."""
    old_device = f"{WEBHOOKS}old"
    remote.carousel_order.append({"id": old_device, "name": "Maison", "category": "services"})
    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Cuisine"})
    legacy = {k: v for k, v in loaded_entry.options.items() if k != CONF_SCREENS}
    hass.config_entries.async_update_entry(
        loaded_entry,
        minor_version=1,
        options={**legacy, CONF_ENTITIES: ["light.kitchen"], CONF_WEBHOOK_SCREEN_NAME: "Maison", CONF_CAROUSEL_ORDER: [BOSE]},
    )

    assert await hass.config_entries.async_setup(loaded_entry.entry_id)
    await hass.async_block_till_done()
    await _wait_sync(loaded_entry)

    assert loaded_entry.state is ConfigEntryState.LOADED
    assert loaded_entry.minor_version == 2
    [screen] = loaded_entry.options[CONF_SCREENS]
    assert (screen["name"], screen["entities"]) == ("Maison", ["light.kitchen"])
    assert loaded_entry.options[CONF_CAROUSEL_ORDER] == [f"home_assistant:{screen['id']}", BOSE]
    assert CONF_ENTITIES not in loaded_entry.options
    assert [item["name"] for item in remote.carousel_order] == ["Maison", "Bose SOLO5", "Panasonic TV"]
    assert old_device not in [item["id"] for item in remote.carousel_order]
