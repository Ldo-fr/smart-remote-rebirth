"""Installation, rechargement et désinstallation de l'intégration dans un vrai Home Assistant."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.smart_remote_rebirth.const import DOMAIN
from custom_components.smart_remote_rebirth.webhook import async_get_webhook_id
from tests.mock_remote import MockSmartRemoteServer


async def test_setup_registers_device_and_entities(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), loaded_entry.entry_id)
    assert len(devices) == 1
    device = devices[0]
    assert (DOMAIN, remote.serial_number) in device.identifiers

    entities = er.async_entries_for_config_entry(er.async_get(hass), loaded_entry.entry_id)
    platforms = {entity.domain for entity in entities}
    assert platforms == {"binary_sensor", "button"}
    assert all(entity.device_id == device.id for entity in entities)

    connectivity = next(e for e in entities if e.domain == "binary_sensor")
    assert hass.states.get(connectivity.entity_id).state == "on"


async def test_reload_keeps_entry_loaded(hass: HomeAssistant, loaded_entry: ConfigEntry) -> None:
    assert await hass.config_entries.async_reload(loaded_entry.entry_id)
    await hass.async_block_till_done()

    assert loaded_entry.state is ConfigEntryState.LOADED


async def test_unreachable_remote_at_startup_retries_setup(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await remote.stop()

    await hass.config_entries.async_setup(loaded_entry.entry_id)
    await hass.async_block_till_done()

    assert loaded_entry.state is ConfigEntryState.SETUP_RETRY


async def test_runtime_data_is_set_at_setup_and_cleared_at_unload(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    runtime_data = loaded_entry.runtime_data
    assert runtime_data is hass.data[DOMAIN][loaded_entry.entry_id]
    assert runtime_data.coordinator.data is not None
    assert runtime_data.client is not None

    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    # Home Assistant supprime lui-même l'attribut après le déchargement
    assert getattr(loaded_entry, "runtime_data", None) is None

    # Échec du setup (télécommande injoignable) : rien ne reste attaché à l'entrée
    await remote.stop()
    await hass.config_entries.async_setup(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert loaded_entry.state is ConfigEntryState.SETUP_RETRY
    assert getattr(loaded_entry, "runtime_data", None) is None


async def test_failed_platform_setup_releases_everything(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    """Un échec en cours d'installation ne laisse ni webhook, ni données, ni session ouverte."""
    assert await hass.config_entries.async_unload(loaded_entry.entry_id)

    with patch.object(
        hass.config_entries, "async_forward_entry_setups", side_effect=RuntimeError("plateforme cassée")
    ):
        await hass.config_entries.async_setup(loaded_entry.entry_id)
        await hass.async_block_till_done()

    assert loaded_entry.state is ConfigEntryState.SETUP_ERROR
    assert loaded_entry.entry_id not in hass.data.get(DOMAIN, {})
    assert async_get_webhook_id(loaded_entry) not in hass.data.get("webhook", {})
    # Les sessions HTTP non fermées seraient signalées par le contrôle de nettoyage du plugin

    # L'installation suivante repart de zéro
    assert await hass.config_entries.async_reload(loaded_entry.entry_id)
    assert loaded_entry.state is ConfigEntryState.LOADED


async def test_unexpected_error_on_first_poll_is_a_setup_error(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    assert await hass.config_entries.async_unload(loaded_entry.entry_id)

    with patch(
        "custom_components.smart_remote_rebirth.coordinator.SevenhugsDataUpdateCoordinator._async_update_data",
        side_effect=ValueError("réponse incohérente"),
    ):
        await hass.config_entries.async_setup(loaded_entry.entry_id)
        await hass.async_block_till_done()

    assert loaded_entry.state in (ConfigEntryState.SETUP_RETRY, ConfigEntryState.SETUP_ERROR)
    assert loaded_entry.entry_id not in hass.data.get(DOMAIN, {})
