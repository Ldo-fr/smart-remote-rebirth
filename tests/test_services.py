"""Services de l'intégration appelés à travers le vrai registre de services de Home Assistant."""

from __future__ import annotations

from collections.abc import AsyncIterator

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
import pytest
import voluptuous as vol

from custom_components.smart_remote_rebirth.const import (
    DOMAIN,
    SERVICE_RESTORE_CUSTOM_UI_LAYOUT,
    SERVICE_SET_CAROUSEL_ORDER,
    SERVICE_SET_CUSTOM_UI_LAYOUT,
)
from tests.conftest import async_pair_remote
from tests.mock_remote import MockSmartRemoteServer

PANASONIC = "sevenhugs.control.infrared:osm_T3825_31572c5c"
BOSE = "sevenhugs.control.infrared:SOLO5_M3708_fff1980f"


@pytest.fixture
async def second_remote(socket_enabled: None) -> AsyncIterator[MockSmartRemoteServer]:
    """Seconde télécommande, de numéro de série distinct."""
    server = MockSmartRemoteServer(pair_setup_delay=0.0)
    server.serial_number = "b17fe048b48b260140"
    await server.start()
    yield server
    await server.stop()


async def test_services_are_registered_once_without_entries(hass: HomeAssistant, loaded_entry: ConfigEntry) -> None:
    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()

    # Enregistrés dans async_setup : ils restent disponibles (et documentés) sans télécommande chargée
    for service in (SERVICE_SET_CAROUSEL_ORDER, SERVICE_SET_CUSTOM_UI_LAYOUT, SERVICE_RESTORE_CUSTOM_UI_LAYOUT):
        assert hass.services.has_service(DOMAIN, service)

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, SERVICE_SET_CAROUSEL_ORDER, {"items": [BOSE]}, blocking=True
        )


async def test_set_carousel_order_reorders_screens_by_name(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await hass.services.async_call(DOMAIN, SERVICE_SET_CAROUSEL_ORDER, {"items": ["Bose SOLO5"]}, blocking=True)

    assert [item["id"] for item in remote.carousel_order][:2] == [BOSE, PANASONIC]


async def test_custom_ui_layout_is_pushed_then_restored(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_CUSTOM_UI_LAYOUT,
        {"device": "Panasonic TV", "widgets": [{"type": "volume_channel"}, {"type": "button", "key": "mute"}]},
        blocking=True,
    )
    assert PANASONIC in remote.custom_ui_store
    pushed = str(remote.custom_ui_store[PANASONIC])
    assert "volume_channel" in pushed and "mute" in pushed

    # Ancien nom du paramètre, toujours accepté
    await hass.services.async_call(
        DOMAIN, SERVICE_RESTORE_CUSTOM_UI_LAYOUT, {"component_id": PANASONIC}, blocking=True
    )
    assert remote.restored_custom_ui_ids == [PANASONIC]
    assert PANASONIC not in remote.custom_ui_store


async def test_custom_ui_layout_requires_a_device(hass: HomeAssistant, loaded_entry: ConfigEntry) -> None:
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(DOMAIN, SERVICE_SET_CUSTOM_UI_LAYOUT, {"widgets": []}, blocking=True)


async def test_entry_id_is_required_with_several_remotes(
    hass: HomeAssistant,
    loaded_entry: ConfigEntry,
    remote: MockSmartRemoteServer,
    second_remote: MockSmartRemoteServer,
) -> None:
    second_entry = await async_pair_remote(hass, second_remote)

    with pytest.raises(ServiceValidationError) as several:
        await hass.services.async_call(DOMAIN, SERVICE_SET_CAROUSEL_ORDER, {"items": ["Bose SOLO5"]}, blocking=True)
    assert several.value.translation_key == "several_remotes"
    assert loaded_entry.entry_id in str(several.value)

    await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_CAROUSEL_ORDER,
        {"items": ["Bose SOLO5"], "entry_id": second_entry.entry_id},
        blocking=True,
    )
    assert [item["id"] for item in second_remote.carousel_order][:2] == [BOSE, PANASONIC]
    assert [item["id"] for item in remote.carousel_order][:2] == [PANASONIC, BOSE]

    assert await hass.config_entries.async_unload(second_entry.entry_id)
