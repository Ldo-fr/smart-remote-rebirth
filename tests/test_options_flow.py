"""Flux d'options contre le vrai gestionnaire d'options de Home Assistant."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.smart_remote_rebirth.const import (
    CONF_CAROUSEL_ORDER,
    CONF_DELETE_DEVICES,
    CONF_POLLING_INTERVAL,
    CONF_PUSHED_SCREENS,
    CONF_SCREENS,
    CONF_TRIGGER_RESYNC,
)
from tests.conftest import async_set_options
from tests.mock_remote import MockSmartRemoteServer

PANASONIC = "sevenhugs.control.infrared:osm_T3825_31572c5c"
BOSE = "sevenhugs.control.infrared:SOLO5_M3708_fff1980f"
WEBHOOKS = "sevenhugs.control.webhooks:"
LIVING = {"id": "living", "name": "Salon", "entities": ["light.kitchen"]}
BEDROOM = {"id": "bedroom", "name": "Chambre", "entities": ["switch.fan"]}


async def _open(hass: HomeAssistant, entry: ConfigEntry, step: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    return await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": step})


async def _submit(hass: HomeAssistant, result: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    result = await hass.config_entries.options.async_configure(result["flow_id"], data)
    await hass.async_block_till_done()
    return result


async def _with_screens(hass: HomeAssistant, entry: ConfigEntry, *screens: dict[str, Any]) -> None:
    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Cuisine"})
    hass.states.async_set("switch.fan", "off", {"friendly_name": "Ventilateur"})
    await async_set_options(hass, entry, **{CONF_SCREENS: list(screens)})
    if entry.runtime_data.sync_task is not None:
        await entry.runtime_data.sync_task


def _choices(form: dict[str, Any], field: str) -> list[dict[str, str]]:
    for marker, validator in form["data_schema"].schema.items():
        if str(marker) == field:
            return list(validator.config["options"])
    raise KeyError(field)


async def test_menu_offers_the_four_settings(hass: HomeAssistant, loaded_entry: ConfigEntry) -> None:
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)

    assert result["type"] is FlowResultType.MENU
    assert list(result["menu_options"]) == ["ha_screens", "carousel", "screen", "advanced"]


async def test_new_pairing_has_one_empty_home_assistant_screen(hass: HomeAssistant, loaded_entry: ConfigEntry) -> None:
    [screen] = loaded_entry.options[CONF_SCREENS]
    assert (screen["name"], screen["entities"]) == ("Home Assistant", [])


async def test_screen_list_shows_each_screen_and_an_add_choice(hass: HomeAssistant, loaded_entry: ConfigEntry) -> None:
    await _with_screens(hass, loaded_entry, LIVING, BEDROOM)

    form = await _open(hass, loaded_entry, "ha_screens")

    assert form["step_id"] == "ha_screens"
    assert _choices(form, "screen") == [
        {"value": "living", "label": "🏠 Salon (1)"},
        {"value": "bedroom", "label": "🏠 Chambre (1)"},
        {"value": "new", "label": "➕ Add a screen"},
    ]


async def test_adding_a_screen_puts_it_on_the_remote(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _with_screens(hass, loaded_entry, LIVING)
    await async_set_options(hass, loaded_entry, **{CONF_CAROUSEL_ORDER: [PANASONIC, "home_assistant:living"]})

    form = await _submit(hass, await _open(hass, loaded_entry, "ha_screens"), {"screen": "new"})
    assert form["step_id"] == "ha_screen_edit"
    assert "delete" not in [str(marker) for marker in form["data_schema"].schema]
    result = await _submit(hass, form, {"name": " Chambre ", "entities": ["switch.fan"]})
    await loaded_entry.runtime_data.sync_task

    assert result["type"] is FlowResultType.CREATE_ENTRY
    new = loaded_entry.options[CONF_SCREENS][1]
    assert (new["name"], new["entities"]) == ("Chambre", ["switch.fan"])
    assert loaded_entry.options[CONF_CAROUSEL_ORDER][-1] == f"home_assistant:{new['id']}"
    assert [item["name"] for item in remote.carousel_order] == ["Panasonic TV", "Salon", "Chambre", "Bose SOLO5"]


async def test_editing_a_screen_changes_its_buttons(hass: HomeAssistant, loaded_entry: ConfigEntry) -> None:
    await _with_screens(hass, loaded_entry, LIVING, BEDROOM)

    form = await _submit(hass, await _open(hass, loaded_entry, "ha_screens"), {"screen": "living"})
    defaults = {str(marker): marker.default() for marker in form["data_schema"].schema if hasattr(marker, "default")}
    assert defaults == {"name": "Salon", "entities": ["light.kitchen"], "delete": False}
    await _submit(hass, form, {"name": "Séjour", "entities": ["switch.fan", "light.kitchen"]})

    assert loaded_entry.options[CONF_SCREENS] == [
        {"id": "living", "name": "Séjour", "entities": ["switch.fan", "light.kitchen"]},
        BEDROOM,
    ]


async def test_screen_names_must_be_set_and_unique(hass: HomeAssistant, loaded_entry: ConfigEntry) -> None:
    await _with_screens(hass, loaded_entry, LIVING, BEDROOM)
    form = await _submit(hass, await _open(hass, loaded_entry, "ha_screens"), {"screen": "living"})

    result = await _submit(hass, form, {"name": "  ", "entities": []})
    assert result["errors"] == {"name": "screen_name_required"}
    result = await _submit(hass, result, {"name": "chambre", "entities": []})
    assert result["errors"] == {"name": "screen_name_exists"}
    assert loaded_entry.options[CONF_SCREENS] == [LIVING, BEDROOM]


async def test_deleting_a_screen_removes_it_from_the_remote(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _with_screens(hass, loaded_entry, LIVING, BEDROOM)
    await async_set_options(hass, loaded_entry, **{CONF_CAROUSEL_ORDER: ["home_assistant:living", "home_assistant:bedroom"]})
    bedroom_device = loaded_entry.data[CONF_PUSHED_SCREENS]["bedroom"]["device"]

    form = await _submit(hass, await _open(hass, loaded_entry, "ha_screens"), {"screen": "bedroom"})
    await _submit(hass, form, {"name": "Chambre", "entities": ["switch.fan"], "delete": True})
    await loaded_entry.runtime_data.sync_task

    assert loaded_entry.options[CONF_SCREENS] == [LIVING]
    assert loaded_entry.options[CONF_CAROUSEL_ORDER] == ["home_assistant:living"]
    assert bedroom_device not in [item["id"] for item in remote.carousel_order]


async def test_screen_order_lists_home_assistant_screens_and_devices(
    hass: HomeAssistant, loaded_entry: ConfigEntry
) -> None:
    await _with_screens(hass, loaded_entry, LIVING, BEDROOM)
    await loaded_entry.runtime_data.coordinator.async_refresh()

    form = await _open(hass, loaded_entry, "carousel")

    assert _choices(form, "order") == [
        {"value": "home_assistant:living", "label": "🏠 Salon"},
        {"value": "home_assistant:bedroom", "label": "🏠 Chambre"},
        {"value": PANASONIC, "label": "📟 Panasonic TV"},
        {"value": BOSE, "label": "📟 Bose SOLO5"},
    ]


async def test_saving_the_order_reorders_the_carousel(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _with_screens(hass, loaded_entry, LIVING, BEDROOM)
    await loaded_entry.runtime_data.coordinator.async_refresh()
    remote.lua_steps_called.clear()

    form = await _open(hass, loaded_entry, "carousel")
    await _submit(hass, form, {"order": [BOSE, "home_assistant:bedroom", PANASONIC, "home_assistant:living"]})
    await loaded_entry.runtime_data.sync_task

    assert remote.lua_steps_called == []
    assert [item["name"] for item in remote.carousel_order] == ["Bose SOLO5", "Chambre", "Panasonic TV", "Salon"]


async def test_removing_a_device_deletes_it_once_but_screens_stay(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _with_screens(hass, loaded_entry, LIVING)
    await loaded_entry.runtime_data.coordinator.async_refresh()

    form = await _open(hass, loaded_entry, "carousel")
    result = await _submit(hass, form, {"order": [PANASONIC]})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    # Un écran Home Assistant retiré de la liste reste, à la fin ; un appareil retiré est supprimé
    assert loaded_entry.options[CONF_CAROUSEL_ORDER] == [PANASONIC, "home_assistant:living"]
    assert [item["name"] for item in remote.carousel_order] == ["Panasonic TV", "Salon"]
    # Option ponctuelle : effacée une fois exécutée, pour ne pas être rejouée au prochain démarrage
    assert not loaded_entry.options.get(CONF_DELETE_DEVICES)
    assert loaded_entry.state is ConfigEntryState.LOADED


async def test_order_falls_back_to_the_saved_one_before_the_remote_is_read(
    hass: HomeAssistant, loaded_entry: ConfigEntry
) -> None:
    await _with_screens(hass, loaded_entry, LIVING)
    await async_set_options(hass, loaded_entry, **{CONF_CAROUSEL_ORDER: [BOSE, "home_assistant:living"]})
    loaded_entry.runtime_data.coordinator.data = {}

    form = await _open(hass, loaded_entry, "carousel")

    assert _choices(form, "order") == [
        {"value": BOSE, "label": f"📟 {BOSE}"},
        {"value": "home_assistant:living", "label": "🏠 Salon"},
    ]


async def test_advanced_settings_save_polling_and_resend_the_screens(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _with_screens(hass, loaded_entry, LIVING)
    remote.lua_steps_called.clear()

    result = await _submit(hass, await _open(hass, loaded_entry, "advanced"), {CONF_POLLING_INTERVAL: 30})
    await loaded_entry.runtime_data.sync_task

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert loaded_entry.options[CONF_POLLING_INTERVAL] == 30
    assert remote.lua_steps_called.count("done") == 1
    assert loaded_entry.options[CONF_TRIGGER_RESYNC] is False


async def test_polling_interval_out_of_range_is_rejected(hass: HomeAssistant, loaded_entry: ConfigEntry) -> None:
    result = await _open(hass, loaded_entry, "advanced")

    try:
        await hass.config_entries.options.async_configure(result["flow_id"], {CONF_POLLING_INTERVAL: 5})
    except Exception as err:  # noqa: BLE001 - le type exact dépend de la version de HA
        assert "polling_interval" in str(err)
    else:
        raise AssertionError("un intervalle de 5 s aurait dû être refusé")
    assert loaded_entry.options[CONF_POLLING_INTERVAL] != 5
