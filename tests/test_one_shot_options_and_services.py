"""Tests des options à usage unique et des services Home Assistant.

Options à usage unique :
- ``delete_devices`` est effacée une fois les appareils supprimés (ou déjà absents), et conservée
  si la suppression échoue (nouvelle tentative au démarrage suivant).
- ``trigger_resync`` est remise à False après une synchronisation réussie des boutons.
- Ces remises à zéro ne rechargent pas l'intégration et n'écrasent pas un changement d'options
  fait entre-temps par l'utilisateur.

Services :
- Enregistrés une seule fois par ``async_setup`` et conservés au déchargement d'une télécommande.
- Paramètres validés par schéma (types, alias rétro-compatibles, « device » obligatoire).
- ``entry_id`` obligatoire quand plusieurs télécommandes sont chargées.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from cryptography.hazmat.primitives.asymmetric import ed25519
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.core_config import async_process_ha_core_config
from homeassistant.exceptions import HomeAssistantError
import probatio as vol
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.smart_remote_rebirth import (
    async_setup,
    update_listener,
)
from custom_components.smart_remote_rebirth.client import AsyncSmartRemoteClient, SmartRemoteConnectionError
from custom_components.smart_remote_rebirth.const import (
    CONF_AUTO_SYNC_WEBHOOKS,
    CONF_CLIENT_PRIVATE_KEY,
    CONF_CLIENT_PUBLIC_KEY,
    CONF_CONTROLLER_ID,
    CONF_DELETE_DEVICES,
    CONF_ENTITIES,
    CONF_HOST,
    CONF_PORT,
    CONF_REMOTE_ID,
    CONF_REMOTE_PUBLIC_KEY,
    CONF_SERIAL_NUMBER,
    CONF_SESSION_READ_KEY,
    CONF_SESSION_WRITE_KEY,
    CONF_TRIGGER_RESYNC,
    CONF_WEBHOOK_ID,
    DOMAIN,
    SERVICE_RESTORE_CUSTOM_UI_LAYOUT,
    SERVICE_SET_CAROUSEL_ORDER,
    SERVICE_SET_CUSTOM_UI_LAYOUT,
)
from custom_components.smart_remote_rebirth.entry_updates import async_clear_one_shot_options
from custom_components.smart_remote_rebirth.runtime import SmartRemoteData
from custom_components.smart_remote_rebirth.services import (
    RESTORE_CUSTOM_UI_LAYOUT_SCHEMA,
    SET_CAROUSEL_ORDER_SCHEMA,
    SET_CUSTOM_UI_LAYOUT_SCHEMA,
)
from tests.conftest import setup_via_ha, unload_via_ha
from tests.mock_remote import MockSmartRemoteServer
from tests.unittest_compat import UnittestAssertions

PANASONIC_ID = "sevenhugs.control.infrared:osm_T3825_31572c5c"
SERVICES = (SERVICE_SET_CAROUSEL_ORDER, SERVICE_SET_CUSTOM_UI_LAYOUT, SERVICE_RESTORE_CUSTOM_UI_LAYOUT)


def _make_entry(server: MockSmartRemoteServer, entry_id: str, options: dict[str, Any]) -> ConfigEntry:
    client_sk = ed25519.Ed25519PrivateKey.generate()
    return MockConfigEntry(
        entry_id=entry_id,
        domain=DOMAIN,
        title=f"Smart Remote ({entry_id})",
        data={
            CONF_HOST: server.host,
            CONF_PORT: server.port,
            CONF_SERIAL_NUMBER: f"SN_{entry_id}",
            CONF_REMOTE_ID: "5726",
            CONF_CONTROLLER_ID: f"ctrl_{entry_id}",
            CONF_CLIENT_PRIVATE_KEY: client_sk.private_bytes_raw().hex(),
            CONF_CLIENT_PUBLIC_KEY: client_sk.public_key().public_bytes_raw().hex(),
            CONF_REMOTE_PUBLIC_KEY: server.remote_pk.hex(),
            CONF_SESSION_WRITE_KEY: "03" * 32,
            CONF_SESSION_READ_KEY: "04" * 32,
            CONF_WEBHOOK_ID: None,  # appairage récent : pas de transition de webhook
        },
        options=options,
        unique_id=f"SN_{entry_id}",
    )


class TestOneShotOptions(UnittestAssertions):
    """Les options à usage unique ne sont pas rejouées à chaque démarrage."""

    @pytest.fixture(autouse=True)
    async def _ha_setup(self, hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[None]:
        """Vrai Home Assistant de pytest-homeassistant-custom-component (remplace asyncSetUp)."""
        self.hass = hass
        await async_process_ha_core_config(hass, {"internal_url": "http://127.0.0.1:8123"})
        self.server = MockSmartRemoteServer(pair_setup_delay=0.01)
        await self.server.start()
        self.hass.config_entries.async_reload = AsyncMock()
        yield
        await self.server.stop()



    async def _setup(self, entry: ConfigEntry) -> None:
        entry.add_to_hass(self.hass)
        self.assertTrue(await setup_via_ha(self.hass, entry))
        sync_task = entry.runtime_data.sync_task
        if sync_task is not None:
            await sync_task
        await asyncio.sleep(0)

    async def test_delete_devices_cleared_after_successful_deletion(self) -> None:
        entry = _make_entry(self.server, "del_ok", {CONF_DELETE_DEVICES: [PANASONIC_ID], CONF_AUTO_SYNC_WEBHOOKS: False})
        with patch.object(AsyncSmartRemoteClient, "async_delete_remote_items", AsyncMock(return_value=1)) as delete:
            await self._setup(entry)
            delete.assert_awaited_once_with([PANASONIC_ID])
            self.assertNotIn(CONF_DELETE_DEVICES, entry.options)
            await unload_via_ha(self.hass, entry)

            # Redémarrage : la suppression n'est pas rejouée
            await self._setup(entry)
            delete.assert_awaited_once()
            await unload_via_ha(self.hass, entry)

        self.hass.config_entries.async_reload.assert_not_awaited()

    async def test_delete_devices_kept_when_deletion_fails(self) -> None:
        entry = _make_entry(self.server, "del_fail", {CONF_DELETE_DEVICES: [PANASONIC_ID], CONF_AUTO_SYNC_WEBHOOKS: False})
        failing = AsyncMock(side_effect=SmartRemoteConnectionError("Remote asleep"))
        with patch.object(AsyncSmartRemoteClient, "async_delete_remote_items", failing):
            await self._setup(entry)
        self.assertEqual(entry.options[CONF_DELETE_DEVICES], [PANASONIC_ID])
        await unload_via_ha(self.hass, entry)

    async def test_delete_devices_cleared_when_already_absent(self) -> None:
        entry = _make_entry(
            self.server, "del_absent", {CONF_DELETE_DEVICES: ["sevenhugs.control.infrared:gone"], CONF_AUTO_SYNC_WEBHOOKS: False}
        )
        with patch.object(AsyncSmartRemoteClient, "async_delete_remote_items", AsyncMock()) as delete:
            await self._setup(entry)
            delete.assert_not_awaited()
        self.assertNotIn(CONF_DELETE_DEVICES, entry.options)
        await unload_via_ha(self.hass, entry)

    async def test_trigger_resync_reset_after_successful_sync(self) -> None:
        entry = _make_entry(
            self.server, "resync_ok", {CONF_ENTITIES: ["light.salon"], CONF_TRIGGER_RESYNC: True, CONF_AUTO_SYNC_WEBHOOKS: False}
        )
        with patch.object(AsyncSmartRemoteClient, "async_push_webhooks", AsyncMock(return_value=True)):
            await self._setup(entry)
        self.assertIs(entry.options[CONF_TRIGGER_RESYNC], False)
        self.assertEqual(entry.options[CONF_ENTITIES], ["light.salon"])
        self.hass.config_entries.async_reload.assert_not_awaited()
        await unload_via_ha(self.hass, entry)

    async def test_trigger_resync_kept_when_sync_fails(self) -> None:
        entry = _make_entry(
            self.server, "resync_fail", {CONF_ENTITIES: ["light.salon"], CONF_TRIGGER_RESYNC: True, CONF_AUTO_SYNC_WEBHOOKS: False}
        )
        failing = AsyncMock(side_effect=SmartRemoteConnectionError("Remote asleep"))
        with patch.object(AsyncSmartRemoteClient, "async_push_webhooks", failing):
            await self._setup(entry)
        self.assertIs(entry.options[CONF_TRIGGER_RESYNC], True)
        await unload_via_ha(self.hass, entry)

    def test_concurrent_user_options_change_is_not_overwritten(self) -> None:
        """Si l'utilisateur a changé les options depuis le setup, rien n'est effacé."""
        entry = _make_entry(self.server, "concurrent", {CONF_DELETE_DEVICES: ["a"]})
        entry.add_to_hass(self.hass)
        entry.runtime_data = SmartRemoteData(
            client=MagicMock(),
            session=MagicMock(),
            coordinator=MagicMock(),
            injector=MagicMock(),
            options_at_setup={CONF_DELETE_DEVICES: ["a"]},
        )
        self.hass.config_entries.async_update_entry(entry, options={CONF_DELETE_DEVICES: ["a", "b"]})  # nouvelle demande de l'utilisateur

        self.assertFalse(async_clear_one_shot_options(self.hass, entry, {CONF_DELETE_DEVICES: object()}))
        self.assertEqual(entry.options[CONF_DELETE_DEVICES], ["a", "b"])

    async def test_real_options_change_still_reloads(self) -> None:
        entry = _make_entry(self.server, "reload", {CONF_DELETE_DEVICES: [PANASONIC_ID], CONF_AUTO_SYNC_WEBHOOKS: False})
        with patch.object(AsyncSmartRemoteClient, "async_delete_remote_items", AsyncMock(return_value=1)):
            await self._setup(entry)
        await update_listener(self.hass, entry)
        self.hass.config_entries.async_reload.assert_not_awaited()

        # Le vrai HA appelle lui-même l'écouteur de mise à jour
        self.hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_ENTITIES: ["light.cuisine"]})
        await self.hass.async_block_till_done()
        self.hass.config_entries.async_reload.assert_awaited_once_with(entry.entry_id)
        await unload_via_ha(self.hass, entry)


class TestServiceSchemas(UnittestAssertions):
    """Validation des paramètres des services."""

    @pytest.fixture(autouse=True)
    async def _ha_setup(self, hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[None]:
        """Vrai Home Assistant de pytest-homeassistant-custom-component (remplace asyncSetUp)."""
        self.hass = hass
        await async_process_ha_core_config(hass, {"internal_url": "http://127.0.0.1:8123"})
        yield

    def test_set_carousel_order_schema(self) -> None:
        data = SET_CAROUSEL_ORDER_SCHEMA({"items": [" Panasonic TV ", {"id": "x", "name": "X"}], "pin_ha_first": "true"})
        self.assertEqual(data["items"], ["Panasonic TV", {"id": "x", "name": "X"}])
        self.assertIs(data["pin_ha_first"], True)

        # Alias rétro-compatible
        self.assertEqual(SET_CAROUSEL_ORDER_SCHEMA({"carousel_order": ["a"]})["items"], ["a"])

        for invalid in ({"items": "Panasonic TV"}, {"items": [42]}, {"items": [{"name": "sans id"}]}, {"pin_ha_first": "peut-être"}):
            with self.subTest(invalid=invalid), self.assertRaises(vol.Invalid):
                SET_CAROUSEL_ORDER_SCHEMA(invalid)

    def test_custom_ui_schemas_require_device(self) -> None:
        for schema in (SET_CUSTOM_UI_LAYOUT_SCHEMA, RESTORE_CUSTOM_UI_LAYOUT_SCHEMA):
            with self.subTest(schema=schema):
                self.assertEqual(schema({"device": " Bose "})["device"], "Bose")
                self.assertEqual(schema({"component_id": "pkg:dev"})["device"], "pkg:dev")
                with self.assertRaises(vol.Invalid):
                    schema({})
                with self.assertRaises(vol.Invalid):
                    schema({"device": "   "})

    def test_set_custom_ui_layout_schema_types(self) -> None:
        with self.assertRaises(vol.Invalid):
            SET_CUSTOM_UI_LAYOUT_SCHEMA({"device": "Bose", "widgets": {"type": "button"}})
        with self.assertRaises(vol.Invalid):
            SET_CUSTOM_UI_LAYOUT_SCHEMA({"device": "Bose", "raw_layout": ["pas", "un", "objet"]})


class TestServiceRegistrationAndTargeting(UnittestAssertions):
    """Enregistrement unique des services et choix de la télécommande ciblée."""

    @pytest.fixture(autouse=True)
    async def _ha_setup(self, hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[None]:
        """Vrai Home Assistant de pytest-homeassistant-custom-component (remplace asyncSetUp)."""
        self.hass = hass
        await async_process_ha_core_config(hass, {"internal_url": "http://127.0.0.1:8123"})
        self.assertTrue(await async_setup(self.hass, {}))
        yield


    def _add_remote(self, entry_id: str) -> MagicMock:
        client = MagicMock(spec=AsyncSmartRemoteClient)
        client.async_update_carousel_order = AsyncMock()
        # Télécommande chargée : les services ciblent les entrées à l'état LOADED
        entry = MockConfigEntry(domain=DOMAIN, entry_id=entry_id, title=entry_id)
        entry.add_to_hass(self.hass)
        entry.mock_state(self.hass, ConfigEntryState.LOADED)
        entry.runtime_data = SmartRemoteData(
            client=client, session=MagicMock(), coordinator=AsyncMock(), injector=MagicMock()
        )
        return client

    async def _call(self, service: str, data: dict[str, Any]) -> None:
        await self.hass.services.async_call(DOMAIN, service, data, blocking=True)

    def test_services_registered_by_async_setup(self) -> None:
        for service in SERVICES:
            self.assertTrue(self.hass.services.has_service(DOMAIN, service), service)

    async def test_services_kept_after_entry_unload(self) -> None:
        server = MockSmartRemoteServer(pair_setup_delay=0.01)
        await server.start()
        try:
            entry = _make_entry(server, "unload", {CONF_AUTO_SYNC_WEBHOOKS: False})
            entry.add_to_hass(self.hass)
            await setup_via_ha(self.hass, entry)
            await unload_via_ha(self.hass, entry)
        finally:
            await server.stop()

        for service in SERVICES:
            self.assertTrue(self.hass.services.has_service(DOMAIN, service), service)
        with self.assertRaises(HomeAssistantError):
            await self._call(SERVICE_SET_CAROUSEL_ORDER, {"items": ["a"]})

    async def test_single_remote_is_targeted_without_entry_id(self) -> None:
        client = self._add_remote("only")
        await self._call(SERVICE_SET_CAROUSEL_ORDER, {"items": ["a"]})
        client.async_update_carousel_order.assert_awaited_once()

    async def test_entry_id_required_with_several_remotes(self) -> None:
        client_a = self._add_remote("remote_a")
        client_b = self._add_remote("remote_b")

        with self.assertRaises(HomeAssistantError) as ctx:
            await self._call(SERVICE_SET_CAROUSEL_ORDER, {"items": ["a"]})
        self.assertEqual(ctx.exception.translation_key, "several_remotes")
        client_a.async_update_carousel_order.assert_not_awaited()
        client_b.async_update_carousel_order.assert_not_awaited()

        await self._call(SERVICE_SET_CAROUSEL_ORDER, {"items": ["a"], "entry_id": "remote_b"})
        client_a.async_update_carousel_order.assert_not_awaited()
        client_b.async_update_carousel_order.assert_awaited_once()

    async def test_unknown_entry_id_is_rejected(self) -> None:
        self._add_remote("only")
        with self.assertRaises(HomeAssistantError):
            await self._call(SERVICE_SET_CAROUSEL_ORDER, {"items": ["a"], "entry_id": "inconnue"})

    async def test_invalid_parameters_rejected_before_handler(self) -> None:
        client = self._add_remote("only")
        with self.assertRaises(vol.Invalid):
            await self._call(SERVICE_SET_CAROUSEL_ORDER, {"items": "pas une liste"})
        client.async_update_carousel_order.assert_not_awaited()
