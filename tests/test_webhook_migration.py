"""Migration des entrées créées avant l'identifiant de webhook secret.

Les boutons déjà poussés sur la télécommande visent l'ancienne URL, devinable. Elle reste servie
(avec les mêmes contrôles) jusqu'à ce qu'une synchronisation réussie ait remplacé les boutons.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from aiohttp.test_utils import TestClient
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.smart_remote_rebirth.const import (
    CONF_ENTITIES,
    CONF_LEGACY_WEBHOOK_PENDING,
    CONF_WEBHOOK_ID,
    DOMAIN,
)
from custom_components.smart_remote_rebirth.webhook import async_get_legacy_webhook_id, async_get_webhook_id
from tests.mock_remote import MockSmartRemoteServer

ClientFactory = Callable[[], Awaitable[TestClient]]
PAYLOAD = {"domain": "light", "action": "turn_on", "entity_id": "light.kitchen"}


async def _make_legacy(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Ramène l'entrée à son état d'avant la migration (pas de clé webhook_id) puis la recharge."""
    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Cuisine"})
    data = {k: v for k, v in entry.data.items() if k not in (CONF_WEBHOOK_ID, CONF_LEGACY_WEBHOOK_PENDING)}
    hass.config_entries.async_update_entry(entry, data=data, options={**entry.options, CONF_ENTITIES: ["light.kitchen"]})
    await hass.async_block_till_done()


async def _call(client: TestClient, webhook_id: str) -> int:
    response = await client.post(f"/api/webhook/{webhook_id}", json=PAYLOAD)
    return response.status


async def test_new_pairing_never_serves_the_legacy_url(
    hass: HomeAssistant, loaded_entry: ConfigEntry, hass_client_no_auth: ClientFactory
) -> None:
    assert loaded_entry.data[CONF_WEBHOOK_ID] == async_get_webhook_id(loaded_entry)
    assert CONF_LEGACY_WEBHOOK_PENDING not in loaded_entry.data


async def test_legacy_url_is_retired_once_buttons_are_replaced(
    hass: HomeAssistant,
    loaded_entry: ConfigEntry,
    remote: MockSmartRemoteServer,
    hass_client_no_auth: ClientFactory,
) -> None:
    remote.lua_webhook_buttons.clear()
    await _make_legacy(hass, loaded_entry)

    # La synchronisation forcée a remplacé les boutons : ils visent la nouvelle URL secrète
    secret_id = async_get_webhook_id(loaded_entry)
    legacy_id = async_get_legacy_webhook_id(loaded_entry)
    assert secret_id != legacy_id
    assert remote.lua_webhook_buttons and secret_id in remote.lua_webhook_buttons[0]["url"]
    assert CONF_LEGACY_WEBHOOK_PENDING not in loaded_entry.data

    calls = async_mock_service(hass, "light", "turn_on")
    client = await hass_client_no_auth()
    await _call(client, legacy_id)
    await hass.async_block_till_done()
    assert calls == []
    assert await _call(client, secret_id) == 200
    await hass.async_block_till_done()
    assert len(calls) == 1


async def test_legacy_url_keeps_working_while_the_remote_sleeps(
    hass: HomeAssistant,
    loaded_entry: ConfigEntry,
    remote: MockSmartRemoteServer,
    hass_client_no_auth: ClientFactory,
) -> None:
    # Télécommande endormie pendant la synchronisation : le premier sondage passe, la synchro échoue
    remote.lua_setup_unavailable = True
    await _make_legacy(hass, loaded_entry)
    assert loaded_entry.data[CONF_LEGACY_WEBHOOK_PENDING] is True

    calls = async_mock_service(hass, "light", "turn_on")
    client = await hass_client_no_auth()
    legacy_id = async_get_legacy_webhook_id(loaded_entry)
    assert await _call(client, legacy_id) == 200
    await hass.async_block_till_done()
    assert len(calls) == 1

    # Les contrôles s'appliquent aussi à l'ancienne URL
    response = await client.post(
        f"/api/webhook/{legacy_id}", json={**PAYLOAD, "entity_id": "light.bedroom"}
    )
    assert response.status == 403

    # Réveil : la synchronisation réussit, l'ancienne URL est retirée sans recharger l'intégration
    remote.lua_setup_unavailable = False
    runtime_data = hass.data[DOMAIN][loaded_entry.entry_id]
    assert await runtime_data.injector.async_sync_entities() is True
    await hass.async_block_till_done()

    assert CONF_LEGACY_WEBHOOK_PENDING not in loaded_entry.data
    assert loaded_entry.state is ConfigEntryState.LOADED
    assert hass.data[DOMAIN][loaded_entry.entry_id] is runtime_data  # pas de rechargement
    await _call(client, legacy_id)
    await hass.async_block_till_done()
    assert len(calls) == 1
