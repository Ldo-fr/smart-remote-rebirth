"""Coordinateur, capteur de connectivité et boutons de diagnostic dans un vrai Home Assistant."""

from __future__ import annotations

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
import pytest

from custom_components.smart_remote_rebirth.const import CONF_ENTITIES, DOMAIN
from tests.conftest import async_set_options
from tests.mock_remote import MockSmartRemoteServer


def _entity_id(hass: HomeAssistant, entry: ConfigEntry, key: str) -> str:
    """entity_id d'une entité de l'intégration à partir de sa clé (connectivity, ping, ...)."""
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.unique_id.endswith(f"_{key}"):
            return entity.entity_id
    raise AssertionError(f"aucune entité {key!r}")


async def _enable(hass: HomeAssistant, entry: ConfigEntry, key: str) -> str:
    """Active une entité désactivée par défaut, puis recharge l'entrée pour la créer."""
    entity_id = _entity_id(hass, entry, key)
    er.async_get(hass).async_update_entity(entity_id, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    return entity_id


def _coordinator(hass: HomeAssistant, entry: ConfigEntry):
    return entry.runtime_data.coordinator


async def _refresh(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await _coordinator(hass, entry).async_refresh()
    await hass.async_block_till_done()


async def _press(hass: HomeAssistant, entity_id: str) -> None:
    await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)


async def test_sleeping_remote_stays_connected_until_three_failures(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    """La télécommande s'endort souvent : deux sondages manqués ne la déclarent pas déconnectée."""
    connectivity = _entity_id(hass, loaded_entry, "connectivity")
    force_sync = _entity_id(hass, loaded_entry, "force_sync")
    port = remote.port
    await remote.stop()

    for failures in (1, 2):
        await _refresh(hass, loaded_entry)
        state = hass.states.get(connectivity)
        assert state.state == "on", failures
        assert state.attributes["consecutive_failures"] == failures
        assert hass.states.get(force_sync).state != "unavailable"

    await _refresh(hass, loaded_entry)
    assert hass.states.get(connectivity).state == "off"
    assert hass.states.get(force_sync).state == "unavailable"

    # Réveil : le sondage suivant la retrouve
    await remote.start(port)
    await _refresh(hass, loaded_entry)
    assert hass.states.get(connectivity).state == "on"
    assert hass.states.get(connectivity).attributes["consecutive_failures"] == 0
    assert hass.states.get(force_sync).state != "unavailable"


async def test_buttons_are_pushed_again_when_the_remote_wakes_up(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    """Une synchronisation des boutons ratée (télécommande endormie) est relancée à son réveil."""
    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Cuisine"})
    port = remote.port
    await remote.stop()

    await async_set_options(hass, loaded_entry, **{CONF_ENTITIES: ["light.kitchen"]})
    # Rechargement pendant le sommeil : le setup échoue puis réessaiera
    assert loaded_entry.state is ConfigEntryState.SETUP_RETRY

    await remote.start(port)
    await hass.config_entries.async_reload(loaded_entry.entry_id)
    await hass.async_block_till_done()

    assert loaded_entry.state is ConfigEntryState.LOADED
    assert [button["name"] for button in remote.lua_webhook_buttons] == ["Cuisine"]


async def test_failed_sync_is_retried_on_reconnection(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Cuisine"})
    await async_set_options(hass, loaded_entry, **{CONF_ENTITIES: ["light.kitchen"]})
    injector = loaded_entry.runtime_data.injector
    port = remote.port
    await remote.stop()
    remote.lua_webhook_buttons.clear()

    assert await injector.async_sync_entities() is False
    assert injector.pending_resync is True
    await _refresh(hass, loaded_entry)  # Échec de sondage pendant le sommeil

    await remote.start(port)
    await _refresh(hass, loaded_entry)  # Sondage réussi après un échec : la synchro en attente repart
    await hass.async_block_till_done()

    assert injector.pending_resync is False
    assert [button["name"] for button in remote.lua_webhook_buttons] == ["Cuisine"]


async def test_force_sync_button_pushes_pending_buttons(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Cuisine"})
    await async_set_options(hass, loaded_entry, **{CONF_ENTITIES: ["light.kitchen"]})
    remote.lua_webhook_buttons.clear()
    force_sync = _entity_id(hass, loaded_entry, "force_sync")

    # Boutons déjà à jour : un appui rafraîchit l'état sans tout renvoyer
    await _press(hass, force_sync)
    assert remote.lua_webhook_buttons == []

    # Synchronisation en attente : l'appui renvoie les boutons
    loaded_entry.runtime_data.injector._pending_resync = True  # noqa: SLF001
    await _press(hass, force_sync)
    assert [button["name"] for button in remote.lua_webhook_buttons] == ["Cuisine"]


async def test_only_the_ping_button_is_disabled_by_default(hass: HomeAssistant, loaded_entry: ConfigEntry) -> None:
    registry = er.async_get(hass)
    disabled = {
        entity.unique_id.rsplit("_", 1)[-1]
        for entity in er.async_entries_for_config_entry(registry, loaded_entry.entry_id)
        if entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    }
    assert disabled == {"ping"}
    assert hass.states.get(_entity_id(hass, loaded_entry, "ping")) is None


async def test_ping_and_backup_buttons(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    ping = await _enable(hass, loaded_entry, "ping")
    backup = _entity_id(hass, loaded_entry, "backup_config")

    await _press(hass, ping)
    await _press(hass, backup)
    await hass.async_block_till_done()
    attributes = hass.states.get(backup).attributes
    assert attributes["config_id"] == remote.config_id
    assert attributes["config_name"] == remote.config_name
    assert remote.config_key not in str(attributes)

    await remote.stop()
    with pytest.raises(HomeAssistantError) as ping_error:
        await _press(hass, ping)
    assert ping_error.value.translation_key == "ping_unreachable"
    # Message traduit dans la langue de Home Assistant (anglais par défaut)
    assert str(ping_error.value).startswith("Could not reach the Smart Remote while pinging it")
    with pytest.raises(HomeAssistantError) as backup_error:
        await _press(hass, backup)
    assert backup_error.value.translation_key == "backup_unreachable"


async def test_forgotten_controller_starts_reauthentication(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    """Télécommande réinitialisée : elle ne connaît plus Home Assistant, qui demande un nouvel appairage."""
    remote.reject_pair_verify = True
    _coordinator(hass, loaded_entry).client._is_verified = False  # noqa: SLF001 - nouvelle connexion

    await _refresh(hass, loaded_entry)

    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]
    assert flows[0]["context"]["entry_id"] == loaded_entry.entry_id


async def test_unavailable_remote_is_logged_once(
    hass: HomeAssistant,
    loaded_entry: ConfigEntry,
    remote: MockSmartRemoteServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Règle « log-when-unavailable » : un message à la perte de la télécommande, pas à chaque sondage."""
    port = remote.port
    await remote.stop()

    for _ in range(6):
        await _refresh(hass, loaded_entry)
    lost = [r for r in caplog.records if "ne répond plus" in r.getMessage()]
    assert len(lost) == 1

    caplog.clear()
    await remote.start(port)
    await _refresh(hass, loaded_entry)
    assert any("recovered" in r.getMessage() for r in caplog.records)
