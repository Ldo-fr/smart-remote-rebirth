"""Flux d'options contre le vrai gestionnaire d'options de Home Assistant."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
import pytest

from custom_components.smart_remote_rebirth.client import SmartRemoteConnectionError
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
LIVING = {"id": "living", "name": "Salon", "entities": ["light.kitchen"], "hidden": False}
BEDROOM = {"id": "bedroom", "name": "Chambre", "entities": ["switch.fan"], "hidden": False}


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


def _rows(form: dict[str, Any]) -> list[dict[str, Any]]:
    """Lignes affichées par la liste des écrans (valeur par défaut du champ)."""
    [marker] = form["data_schema"].schema
    return [dict(row) for row in marker.default()]


def _row(key: str, name: str, entities: list[str] | None = None, hidden: bool = False) -> dict[str, Any]:
    return {"key": key, "name": name, "entities": entities or [], "hidden": hidden}


async def _screens_form(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    await entry.runtime_data.coordinator.async_refresh()
    form = await _open(hass, entry, "screens")
    assert form["step_id"] == "screens"
    return form


async def test_menu_offers_screens_and_advanced_settings(hass: HomeAssistant, loaded_entry: ConfigEntry) -> None:
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)

    assert result["type"] is FlowResultType.MENU
    assert list(result["menu_options"]) == ["screens", "advanced"]


async def test_new_pairing_has_one_empty_home_assistant_screen(hass: HomeAssistant, loaded_entry: ConfigEntry) -> None:
    [screen] = loaded_entry.options[CONF_SCREENS]
    assert (screen["name"], screen["entities"], screen["hidden"]) == ("Home Assistant", [], False)


async def test_screen_list_follows_the_remote_carousel(hass: HomeAssistant, loaded_entry: ConfigEntry) -> None:
    await _with_screens(hass, loaded_entry, LIVING, BEDROOM)
    await async_set_options(
        hass, loaded_entry, **{CONF_CAROUSEL_ORDER: [PANASONIC, "home_assistant:bedroom", BOSE, "home_assistant:living"]}
    )
    await loaded_entry.runtime_data.sync_task

    form = await _screens_form(hass, loaded_entry)

    assert _rows(form) == [
        _row(PANASONIC, "Panasonic TV"),
        _row("home_assistant:bedroom", "Chambre", ["switch.fan"]),
        _row(BOSE, "Bose SOLO5"),
        _row("home_assistant:living", "Salon", ["light.kitchen"]),
    ]
    # Le composant liste de Home Assistant : glisser-déposer, crayon, corbeille et « Ajouter »
    [validator] = form["data_schema"].schema.values()
    assert validator.serialize()["selector"]["object"]["multiple"] is True


async def test_reordering_applies_without_resending_buttons(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _with_screens(hass, loaded_entry, LIVING, BEDROOM)
    form = await _screens_form(hass, loaded_entry)
    remote.lua_steps_called.clear()
    rows = {row["key"]: row for row in _rows(form)}

    result = await _submit(hass, form, {"screens": [
        rows[BOSE], rows["home_assistant:bedroom"], rows[PANASONIC], rows["home_assistant:living"],
    ]})
    await loaded_entry.runtime_data.sync_task

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert loaded_entry.options[CONF_CAROUSEL_ORDER] == [BOSE, "home_assistant:bedroom", PANASONIC, "home_assistant:living"]
    assert remote.lua_steps_called == []
    assert [item["name"] for item in remote.carousel_order] == ["Bose SOLO5", "Chambre", "Panasonic TV", "Salon"]


async def test_editing_a_home_assistant_screen_changes_its_name_buttons_and_visibility(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _with_screens(hass, loaded_entry, LIVING, BEDROOM)
    form = await _screens_form(hass, loaded_entry)
    rows = _rows(form)
    for row in rows:
        if row["key"] == "home_assistant:living":
            row.update(name="Séjour", entities=["switch.fan", "light.kitchen"], hidden=True)

    await _submit(hass, form, {"screens": rows})
    await loaded_entry.runtime_data.sync_task

    assert loaded_entry.options[CONF_SCREENS] == [
        {"id": "living", "name": "Séjour", "entities": ["switch.fan", "light.kitchen"], "hidden": True},
        BEDROOM,
    ]
    living = loaded_entry.data[CONF_PUSHED_SCREENS]["living"]["device"]
    shown = next(item for item in remote.carousel_order if item["id"] == living)
    assert (shown["name"], shown["hidden"]) == ("Séjour", True)


async def test_adding_a_screen_puts_it_where_it_was_dropped(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _with_screens(hass, loaded_entry, LIVING)
    form = await _screens_form(hass, loaded_entry)
    rows = _rows(form)
    # « Ajouter » crée une ligne sans clé, que l'utilisateur fait glisser en tête
    new = {"name": " Chambre ", "entities": ["switch.fan"], "hidden": False}

    await _submit(hass, form, {"screens": [new, *rows]})
    await loaded_entry.runtime_data.sync_task

    # Les écrans sont enregistrés dans l'ordre de la liste
    added = loaded_entry.options[CONF_SCREENS][0]
    assert (added["name"], added["entities"]) == ("Chambre", ["switch.fan"])
    assert loaded_entry.options[CONF_CAROUSEL_ORDER][0] == f"home_assistant:{added['id']}"
    assert remote.carousel_order[0]["name"] == "Chambre"


async def test_deleting_lines_removes_the_screen_and_the_device(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await _with_screens(hass, loaded_entry, LIVING, BEDROOM)
    bedroom_device = loaded_entry.data[CONF_PUSHED_SCREENS]["bedroom"]["device"]
    form = await _screens_form(hass, loaded_entry)
    kept = [row for row in _rows(form) if row["key"] not in ("home_assistant:bedroom", PANASONIC)]

    result = await _submit(hass, form, {"screens": kept})
    await loaded_entry.runtime_data.sync_task

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert loaded_entry.options[CONF_SCREENS] == [LIVING]
    ids = [item["id"] for item in remote.carousel_order]
    assert bedroom_device not in ids
    assert PANASONIC not in ids
    # Option ponctuelle : effacée une fois exécutée, pour ne pas être rejouée au prochain démarrage
    assert not loaded_entry.options.get(CONF_DELETE_DEVICES)
    assert loaded_entry.state is ConfigEntryState.LOADED


async def test_renaming_and_hiding_a_device_writes_it_on_the_remote(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    form = await _screens_form(hass, loaded_entry)
    rows = _rows(form)
    for row in rows:
        if row["key"] == BOSE:
            row.update(name="Barre de son", hidden=True)

    result = await _submit(hass, form, {"screens": rows})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    bose = next(item for item in remote.carousel_order if item["id"] == BOSE)
    assert (bose["name"], bose["hidden"]) == ("Barre de son", True)


async def test_unchanged_devices_send_nothing_to_a_sleeping_remote(
    hass: HomeAssistant, loaded_entry: ConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    form = await _screens_form(hass, loaded_entry)
    calls: list[Any] = []

    async def record(*args: Any, **kwargs: Any) -> None:
        calls.append(args)

    monkeypatch.setattr(loaded_entry.runtime_data.client, "async_update_carousel_order", record)
    result = await _submit(hass, form, {"screens": _rows(form)})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert calls == []


async def test_sleeping_remote_keeps_the_form_with_the_changes(
    hass: HomeAssistant, loaded_entry: ConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    form = await _screens_form(hass, loaded_entry)
    options_before = dict(loaded_entry.options)
    rows = _rows(form)
    next(row for row in rows if row["key"] == BOSE)["name"] = "Barre de son"

    async def asleep(*args: Any, **kwargs: Any) -> None:
        raise SmartRemoteConnectionError("asleep")

    monkeypatch.setattr(loaded_entry.runtime_data.client, "async_update_carousel_order", asleep)
    result = await _submit(hass, form, {"screens": rows})

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
    assert _rows(result) == rows
    assert dict(loaded_entry.options) == options_before


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda rows: rows[BOSE].update(name="  "), "screen_name_required"),
        (lambda rows: rows["new"].update(name="home assistant"), "screen_name_exists"),
        (lambda rows: rows[BOSE].update(entities=["light.kitchen"]), "device_entities"),
    ],
)
async def test_invalid_lines_are_refused(
    hass: HomeAssistant, loaded_entry: ConfigEntry, change: Any, error: str
) -> None:
    form = await _screens_form(hass, loaded_entry)
    rows = {row["key"]: row for row in _rows(form)}
    rows["new"] = {"name": "Nouvel écran", "entities": []}
    change(rows)

    result = await _submit(hass, form, {"screens": list(rows.values())})

    assert result["errors"] == {"base": error}


async def test_list_falls_back_to_the_saved_order_before_the_remote_is_read(
    hass: HomeAssistant, loaded_entry: ConfigEntry
) -> None:
    await _with_screens(hass, loaded_entry, LIVING)
    await async_set_options(hass, loaded_entry, **{CONF_CAROUSEL_ORDER: [BOSE, "home_assistant:living", WEBHOOKS + "x", "?"]})
    await loaded_entry.runtime_data.sync_task
    loaded_entry.runtime_data.coordinator.data = {}

    form = await _open(hass, loaded_entry, "screens")

    assert _rows(form) == [_row(BOSE, BOSE), _row("home_assistant:living", "Salon", ["light.kitchen"])]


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


async def test_screen_list_must_be_a_list_of_lines(hass: HomeAssistant, loaded_entry: ConfigEntry) -> None:
    form = await _screens_form(hass, loaded_entry)

    with pytest.raises(InvalidData, match="screens"):
        await hass.config_entries.options.async_configure(form["flow_id"], {"screens": ["Salon"]})
