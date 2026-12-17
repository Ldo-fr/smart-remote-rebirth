"""Services de l'intégration appelés à travers le vrai registre de services de Home Assistant."""

from __future__ import annotations

from collections.abc import AsyncIterator

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import probatio as vol
import pytest

from custom_components.smart_remote_rebirth.const import (
    DOMAIN,
    SERVICE_RESTORE_SCREENS,
    SERVICE_SET_CAROUSEL_ORDER,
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
    for service in (SERVICE_SET_CAROUSEL_ORDER, SERVICE_RESTORE_SCREENS):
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


def _fail(*args, **kwargs):
    async def _raise(*a, **k):
        raise ConnectionError("asleep")

    return _raise


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"items": ["Bose SOLO5"], "pin_ha_first": "yes"}, True),
        ({"items": ["Bose SOLO5"], "pin_ha_first": "off"}, False),
    ],
)
async def test_text_booleans_are_accepted(
    hass: HomeAssistant, loaded_entry: ConfigEntry, monkeypatch: pytest.MonkeyPatch, data: dict, expected: bool
) -> None:
    seen: dict = {}

    async def update(items, *, webhook_screen_name=None, pin_ha_first=False):
        seen["pin"] = pin_ha_first

    monkeypatch.setattr(loaded_entry.runtime_data.client, "async_update_carousel_order", update)
    await hass.services.async_call(DOMAIN, SERVICE_SET_CAROUSEL_ORDER, data, blocking=True)
    assert seen["pin"] is expected


@pytest.mark.parametrize(
    "data",
    [
        {"items": ["Bose SOLO5"], "pin_ha_first": "maybe"},
        {"items": "Bose SOLO5"},
        {"items": [{"name": "no id"}]},
    ],
)
async def test_invalid_carousel_arguments_are_rejected(
    hass: HomeAssistant, loaded_entry: ConfigEntry, data: dict
) -> None:
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(DOMAIN, SERVICE_SET_CAROUSEL_ORDER, data, blocking=True)


async def test_carousel_failure_is_translated(
    hass: HomeAssistant, loaded_entry: ConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(loaded_entry.runtime_data.client, "async_update_carousel_order", _fail())
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(DOMAIN, SERVICE_SET_CAROUSEL_ORDER, {"items": ["Bose SOLO5"]}, blocking=True)
    assert err.value.translation_key == "carousel_update_failed"


@pytest.mark.parametrize("service", ["set_custom_ui_layout", "restore_custom_ui_layout"])
async def test_grid_services_are_gone(hass: HomeAssistant, loaded_entry: ConfigEntry, service: str) -> None:
    """Retirés en 0.12 avec la personnalisation des grilles 6x12."""
    assert not hass.services.has_service(DOMAIN, service)
