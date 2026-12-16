"""Webhook local appelé par la télécommande, à travers la vraie pile HTTP de Home Assistant."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any
from unittest.mock import patch

from aiohttp.test_utils import TestClient
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.core_config import async_process_ha_core_config
from homeassistant.exceptions import HomeAssistantError
import pytest
from pytest_homeassistant_custom_component.common import async_capture_events, async_mock_service

from custom_components.smart_remote_rebirth.const import CONF_ENTITIES, DOMAIN, EVENT_BUTTON_PRESSED
from custom_components.smart_remote_rebirth.webhook import async_get_legacy_webhook_id, async_get_webhook_id
from tests.mock_remote import MockSmartRemoteServer
from tests_ha.conftest import async_set_options

ClientFactory = Callable[[], Awaitable[TestClient]]


async def _post(client: TestClient, webhook_id: str, payload: dict[str, Any]) -> tuple[int, str]:
    response = await client.post(f"/api/webhook/{webhook_id}", json=payload)
    return response.status, await response.text()


async def _expose(hass: HomeAssistant, entry: ConfigEntry, *entities: str) -> list[ServiceCall]:
    """Expose des entités à la télécommande et intercepte les appels light.turn_on."""
    await async_set_options(hass, entry, **{CONF_ENTITIES: list(entities)})
    return async_mock_service(hass, "light", "turn_on")


async def test_exposed_entity_action_calls_service_and_fires_event(
    hass: HomeAssistant,
    loaded_entry: ConfigEntry,
    remote: MockSmartRemoteServer,
    hass_client_no_auth: ClientFactory,
) -> None:
    calls = await _expose(hass, loaded_entry, "light.kitchen")
    events = async_capture_events(hass, EVENT_BUTTON_PRESSED)
    client = await hass_client_no_auth()

    status, _ = await _post(
        client,
        async_get_webhook_id(loaded_entry),
        {"domain": "light", "action": "turn_on", "entity_id": "light.kitchen", "params": {"brightness": 128}},
    )
    await hass.async_block_till_done()

    assert status == 200
    assert len(calls) == 1
    assert calls[0].data == {"entity_id": "light.kitchen", "brightness": 128}
    assert len(events) == 1
    assert events[0].data["entry_id"] == loaded_entry.entry_id
    assert events[0].data["serial_number"] == remote.serial_number


async def test_entity_not_exposed_is_forbidden(
    hass: HomeAssistant, loaded_entry: ConfigEntry, hass_client_no_auth: ClientFactory
) -> None:
    calls = await _expose(hass, loaded_entry, "light.kitchen")
    client = await hass_client_no_auth()

    status, text = await _post(
        client,
        async_get_webhook_id(loaded_entry),
        {"domain": "light", "action": "turn_on", "entity_id": "light.bedroom"},
    )
    await hass.async_block_till_done()

    assert status == 403
    assert "light.bedroom" in text
    assert calls == []


async def test_nothing_exposed_denies_every_call(
    hass: HomeAssistant, loaded_entry: ConfigEntry, hass_client_no_auth: ClientFactory
) -> None:
    calls = async_mock_service(hass, "light", "turn_on")
    client = await hass_client_no_auth()

    status, text = await _post(
        client,
        async_get_webhook_id(loaded_entry),
        {"domain": "light", "action": "turn_on", "entity_id": "light.kitchen"},
    )
    await hass.async_block_till_done()

    assert status == 403
    assert "no entity is exposed" in text
    assert calls == []


async def test_missing_entity_id_and_target_override_are_refused(
    hass: HomeAssistant, loaded_entry: ConfigEntry, hass_client_no_auth: ClientFactory
) -> None:
    calls = await _expose(hass, loaded_entry, "light.kitchen")
    client = await hass_client_no_auth()
    webhook_id = async_get_webhook_id(loaded_entry)

    # Sans entity_id, l'appel viserait toutes les lumières
    status, _ = await _post(client, webhook_id, {"domain": "light", "action": "turn_on"})
    assert status == 403

    # Une cible glissée dans les paramètres ne remplace pas l'entité autorisée
    status, _ = await _post(
        client,
        webhook_id,
        {
            "domain": "light",
            "action": "turn_on",
            "entity_id": "light.kitchen",
            "params": {"entity_id": "light.bedroom", "area_id": "upstairs"},
        },
    )
    await hass.async_block_till_done()

    assert status == 200
    assert [call.data for call in calls] == [{"entity_id": "light.kitchen"}]


async def test_forbidden_domain_and_invalid_payload(
    hass: HomeAssistant, loaded_entry: ConfigEntry, hass_client_no_auth: ClientFactory
) -> None:
    await _expose(hass, loaded_entry, "light.kitchen")
    client = await hass_client_no_auth()
    webhook_id = async_get_webhook_id(loaded_entry)

    status, _ = await _post(client, webhook_id, {"domain": "homeassistant", "action": "restart"})
    assert status == 403

    status, _ = await _post(client, webhook_id, {"action": "turn_on"})
    assert status == 400


async def test_only_the_secret_webhook_id_is_registered(
    hass: HomeAssistant, loaded_entry: ConfigEntry, hass_client_no_auth: ClientFactory
) -> None:
    calls = await _expose(hass, loaded_entry, "light.kitchen")
    client = await hass_client_no_auth()
    payload = {"domain": "light", "action": "turn_on", "entity_id": "light.kitchen"}

    secret_id = async_get_webhook_id(loaded_entry)
    legacy_id = async_get_legacy_webhook_id(loaded_entry)
    assert secret_id != legacy_id
    assert len(secret_id) > len(legacy_id) + 32

    # Home Assistant répond 200 à un webhook inconnu (pour ne pas révéler les identifiants) mais n'appelle rien
    await _post(client, legacy_id, payload)
    await hass.async_block_till_done()
    assert calls == []

    await _post(client, secret_id, payload)
    await hass.async_block_till_done()
    assert len(calls) == 1


async def test_webhook_is_unregistered_at_unload(
    hass: HomeAssistant, loaded_entry: ConfigEntry, hass_client_no_auth: ClientFactory
) -> None:
    calls = await _expose(hass, loaded_entry, "light.kitchen")
    client = await hass_client_no_auth()
    webhook_id = async_get_webhook_id(loaded_entry)

    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await _post(client, webhook_id, {"domain": "light", "action": "turn_on", "entity_id": "light.kitchen"})
    await hass.async_block_till_done()

    assert calls == []


async def test_buttons_synced_to_the_remote_call_their_service_through_the_webhook(
    hass: HomeAssistant,
    loaded_entry: ConfigEntry,
    remote: MockSmartRemoteServer,
    hass_client_no_auth: ClientFactory,
) -> None:
    """Boucle complète : options → boutons poussés sur la télécommande → appui → service appelé."""
    await async_process_ha_core_config(hass, {"internal_url": "http://192.168.1.10:8123"})
    hass.states.async_set("light.kitchen", "off", {"friendly_name": "Cuisine"})
    await _expose(hass, loaded_entry, "light.kitchen")
    calls = async_mock_service(hass, "light", "toggle")  # Un bouton de lumière bascule son état

    assert len(remote.lua_webhook_buttons) == 1
    button = remote.lua_webhook_buttons[0]
    assert button["name"] == "Cuisine"
    webhook_id = async_get_webhook_id(loaded_entry)
    assert button["url"] == f"http://192.168.1.10:8123/api/webhook/{webhook_id}"

    # La télécommande envoie exactement le corps enregistré dans le bouton
    client = await hass_client_no_auth()
    response = await client.post(
        f"/api/webhook/{webhook_id}", data=button["body"], headers={"Content-Type": "application/json"}
    )
    await hass.async_block_till_done()

    assert response.status == 200
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == "light.kitchen"


@pytest.mark.parametrize(
    "payload",
    [
        {"domain": "light", "service": "turn_on", "entity_id": "light.kitchen"},
        {"domain": "light", "action": "light.turn_on", "entity_id": "light.kitchen"},
        {"domain": "light", "action": "turn_on", "entity_id": ["light.kitchen", "light.hall"]},
    ],
    ids=["service-alias", "domain-prefixed-action", "entity-list"],
)
async def test_accepted_payload_variants(
    hass: HomeAssistant, loaded_entry: ConfigEntry, hass_client_no_auth: ClientFactory, payload: dict[str, Any]
) -> None:
    calls = await _expose(hass, loaded_entry, "light.kitchen", "light.hall")
    client = await hass_client_no_auth()

    status, _ = await _post(client, async_get_webhook_id(loaded_entry), payload)
    await hass.async_block_till_done()

    assert status == 200
    assert [call.data["entity_id"] for call in calls] == [payload["entity_id"]]


@pytest.mark.parametrize(
    ("payload", "expected_status"),
    [
        ({"domain": "light", "action": "reload", "entity_id": "light.kitchen"}, 403),
        ({"domain": "light", "action": "turn_on", "entity_id": "switch.kitchen"}, 403),
        ({"domain": "light", "action": "turn_on", "entity_id": ["light.kitchen", "light.bedroom"]}, 403),
        ({"domain": "light", "entity_id": "light.kitchen"}, 400),
        ({"domain": 1, "action": "turn_on", "entity_id": "light.kitchen"}, 400),
        (["light", "turn_on"], 400),
    ],
    ids=[
        "action-not-allowed",
        "entity-of-another-domain",
        "one-entity-not-exposed",
        "missing-action",
        "non-string-domain",
        "non-object-body",
    ],
)
async def test_refused_payloads(
    hass: HomeAssistant,
    loaded_entry: ConfigEntry,
    hass_client_no_auth: ClientFactory,
    payload: Any,
    expected_status: int,
) -> None:
    calls = await _expose(hass, loaded_entry, "light.kitchen")
    client = await hass_client_no_auth()

    response = await client.post(f"/api/webhook/{async_get_webhook_id(loaded_entry)}", json=payload)
    await hass.async_block_till_done()

    assert response.status == expected_status
    assert calls == []


async def test_malformed_json_and_get_method_are_refused(
    hass: HomeAssistant, loaded_entry: ConfigEntry, hass_client_no_auth: ClientFactory
) -> None:
    calls = await _expose(hass, loaded_entry, "light.kitchen")
    client = await hass_client_no_auth()
    url = f"/api/webhook/{async_get_webhook_id(loaded_entry)}"

    response = await client.post(url, data="{not json", headers={"Content-Type": "application/json"})
    assert response.status == 400

    response = await client.get(url)
    assert response.status == 405
    assert calls == []


async def test_failing_service_still_answers_200(
    hass: HomeAssistant, loaded_entry: ConfigEntry, hass_client_no_auth: ClientFactory
) -> None:
    await async_set_options(hass, loaded_entry, **{CONF_ENTITIES: ["light.kitchen"]})

    async def _failing_service(call: ServiceCall) -> None:
        raise HomeAssistantError("light offline")

    hass.services.async_register("light", "turn_on", _failing_service)
    client = await hass_client_no_auth()

    status, _ = await _post(
        client,
        async_get_webhook_id(loaded_entry),
        {"domain": "light", "action": "turn_on", "entity_id": "light.kitchen"},
    )
    await hass.async_block_till_done()

    # La télécommande n'a rien à faire d'une erreur côté HA : pas de nouvel essai, pas de blocage
    assert status == 200


async def test_button_press_wakes_the_coordinator(
    hass: HomeAssistant, loaded_entry: ConfigEntry, hass_client_no_auth: ClientFactory
) -> None:
    """Un appui prouve que la télécommande est réveillée : on en profite pour rafraîchir son état."""
    await _expose(hass, loaded_entry, "light.kitchen")
    coordinator = hass.data[DOMAIN][loaded_entry.entry_id].coordinator
    client = await hass_client_no_auth()

    with patch.object(coordinator, "async_handle_wake_up", wraps=coordinator.async_handle_wake_up) as wake_up:
        status, _ = await _post(
            client,
            async_get_webhook_id(loaded_entry),
            {"domain": "light", "action": "turn_on", "entity_id": "light.kitchen"},
        )
        await hass.async_block_till_done()

    assert status == 200
    wake_up.assert_called_once_with("webhook")
