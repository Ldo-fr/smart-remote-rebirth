"""Flux d'options contre le vrai gestionnaire d'options de Home Assistant."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.smart_remote_rebirth.const import (
    CONF_DELETE_DEVICES,
    CONF_ENTITIES,
    CONF_POLLING_INTERVAL,
)
from tests.mock_remote import MockSmartRemoteServer

PANASONIC = "sevenhugs.control.infrared:osm_T3825_31572c5c"
BOSE = "sevenhugs.control.infrared:SOLO5_M3708_fff1980f"


async def test_menu_offers_carousel_and_one_entry_per_remote_device(
    hass: HomeAssistant, loaded_entry: ConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)

    assert result["type"] is FlowResultType.MENU
    assert list(result["menu_options"]) == ["carousel", "custom_device_0", "custom_device_1"]


async def test_saving_entities_and_polling_updates_options_and_reloads(
    hass: HomeAssistant, loaded_entry: ConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "carousel"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "carousel"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_ENTITIES: ["light.kitchen", PANASONIC, BOSE],
            "advanced_settings": {CONF_POLLING_INTERVAL: 30},
        },
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    # Les appareils internes de la télécommande ne sont pas des entités Home Assistant
    assert loaded_entry.options[CONF_ENTITIES] == ["light.kitchen"]
    assert loaded_entry.options[CONF_POLLING_INTERVAL] == 30
    assert loaded_entry.state is ConfigEntryState.LOADED


async def test_polling_interval_out_of_range_is_rejected(hass: HomeAssistant, loaded_entry: ConfigEntry) -> None:
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "carousel"})

    try:
        await hass.config_entries.options.async_configure(
            result["flow_id"], {"advanced_settings": {CONF_POLLING_INTERVAL: 5}}
        )
    except Exception as err:  # noqa: BLE001 - le type exact dépend de la version de HA
        assert "polling_interval" in str(err)
    else:
        raise AssertionError("un intervalle de 5 s aurait dû être refusé")
    assert loaded_entry.options[CONF_POLLING_INTERVAL] != 5


async def test_removing_a_remote_device_deletes_it_once(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "carousel"})

    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_ENTITIES: [PANASONIC]})
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert [item["id"] for item in remote.carousel_order] == [PANASONIC]
    # Option ponctuelle : effacée une fois exécutée, pour ne pas être rejouée au prochain démarrage
    assert not loaded_entry.options.get(CONF_DELETE_DEVICES)
    assert loaded_entry.state is ConfigEntryState.LOADED
