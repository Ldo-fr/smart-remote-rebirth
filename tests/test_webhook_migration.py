"""Tests de la migration vers un identifiant de webhook secret.

Couvre :
- La génération de l'identifiant secret au premier setup (nouvel appairage ou ancienne entrée).
- La période de transition : l'ancien webhook devinable reste servi, avec les mêmes contrôles,
  tant que les boutons de la télécommande n'ont pas été re-provisionnés (télécommande en veille).
- La clôture de la transition après une synchronisation réussie, sans rechargement de l'intégration.
"""

from __future__ import annotations

import os
import sys
import unittest
from typing import Any
from unittest.mock import AsyncMock, MagicMock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import tests.ha_mock  # noqa: F401
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.smart_remote_rebirth import (
    SevenhugsData,
    _async_ensure_secret_webhook_id,
    update_listener,
)
from custom_components.smart_remote_rebirth.client import AsyncSmartRemoteClient, SevenhugsConnectionError
from custom_components.smart_remote_rebirth.const import (
    CONF_ENTITIES,
    CONF_HOST,
    CONF_LEGACY_WEBHOOK_PENDING,
    CONF_PORT,
    CONF_REMOTE_ID,
    CONF_SERIAL_NUMBER,
    CONF_WEBHOOK_ID,
    DOMAIN,
)
from custom_components.smart_remote_rebirth.lua_injector import SmartRemoteLuaInjector
from custom_components.smart_remote_rebirth.webhook import (
    async_finalize_webhook_migration,
    async_get_legacy_webhook_id,
    async_get_webhook_id,
    async_handle_webhook,
    async_register_webhook,
    async_unregister_webhook,
)

ENTRY_ID = "01JMIGRATIONTESTENTRY0001"
EXPOSED_ENTITY = "light.salon"


class MockRequest:
    """Requête HTTP minimale pour async_handle_webhook."""

    def __init__(self, json_data: Any) -> None:
        self._json_data = json_data
        self.method = "POST"

    async def json(self) -> Any:
        return self._json_data


class TestWebhookMigration(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self) -> None:
        self.hass = HomeAssistant()
        self.options = {CONF_ENTITIES: [EXPOSED_ENTITY]}
        # Entrée créée par une version antérieure : aucune clé webhook_id
        self.entry = ConfigEntry(
            entry_id=ENTRY_ID,
            domain=DOMAIN,
            title="Smart Remote (5726)",
            data={
                CONF_HOST: "192.168.1.50",
                CONF_PORT: 80,
                CONF_SERIAL_NUMBER: "a06fe048b48b",
                CONF_REMOTE_ID: "5726",
            },
            options=dict(self.options),
        )
        self.hass.config_entries.async_add(self.entry)

        self.client = MagicMock(spec=AsyncSmartRemoteClient)
        self.client.keys = {CONF_REMOTE_ID: "5726"}
        self.client.async_push_webhooks = AsyncMock(return_value=True)
        self.runtime_data = SevenhugsData(client=self.client, session=MagicMock(), coordinator=None)
        self.runtime_data["_options_at_setup"] = dict(self.options)
        self.hass.data[DOMAIN] = {ENTRY_ID: self.runtime_data}

    def _webhooks(self) -> dict[str, Any]:
        return self.hass.webhook._webhooks

    # ------------------------------------------------------------------
    # Génération de l'identifiant secret
    # ------------------------------------------------------------------

    def test_legacy_entry_gets_secret_id_and_transition_flag(self) -> None:
        """Une entrée antérieure reçoit un identifiant secret et une période de transition."""
        self.assertTrue(_async_ensure_secret_webhook_id(self.hass, self.entry))
        self.assertTrue(self.entry.data[CONF_WEBHOOK_ID].startswith(f"smart_remote_{ENTRY_ID}_"))
        self.assertIs(self.entry.data[CONF_LEGACY_WEBHOOK_PENDING], True)

        # Idempotent : un second setup ne régénère rien
        secret_id = self.entry.data[CONF_WEBHOOK_ID]
        self.assertFalse(_async_ensure_secret_webhook_id(self.hass, self.entry))
        self.assertEqual(self.entry.data[CONF_WEBHOOK_ID], secret_id)

    def test_new_pairing_gets_secret_id_without_transition(self) -> None:
        """Un nouvel appairage (webhook_id à None) n'ouvre pas l'ancienne URL."""
        self.entry.data = {**self.entry.data, CONF_WEBHOOK_ID: None}
        self.assertTrue(_async_ensure_secret_webhook_id(self.hass, self.entry))
        self.assertTrue(self.entry.data[CONF_WEBHOOK_ID].startswith(f"smart_remote_{ENTRY_ID}_"))
        self.assertNotIn(CONF_LEGACY_WEBHOOK_PENDING, self.entry.data)

        async_register_webhook(self.hass, self.entry)
        self.assertIn(async_get_webhook_id(self.entry), self._webhooks())
        self.assertNotIn(async_get_legacy_webhook_id(self.entry), self._webhooks())

    # ------------------------------------------------------------------
    # Période de transition
    # ------------------------------------------------------------------

    async def test_transition_serves_both_urls_with_same_checks(self) -> None:
        """Pendant la transition, l'ancienne URL fonctionne mais reste soumise aux contrôles."""
        _async_ensure_secret_webhook_id(self.hass, self.entry)
        async_register_webhook(self.hass, self.entry)
        secret_id = async_get_webhook_id(self.entry)
        legacy_id = async_get_legacy_webhook_id(self.entry)
        self.assertIn(secret_id, self._webhooks())
        self.assertIn(legacy_id, self._webhooks())

        allowed = {"domain": "light", "action": "toggle", "entity_id": EXPOSED_ENTITY}
        for wh_id in (secret_id, legacy_id):
            resp = await async_handle_webhook(self.hass, wh_id, MockRequest(allowed))
            self.assertEqual(resp.status, 200, wh_id)

        forbidden = {"domain": "light", "action": "toggle", "entity_id": "light.non_exposee"}
        resp = await async_handle_webhook(self.hass, legacy_id, MockRequest(forbidden))
        self.assertEqual(resp.status, 403)

    async def test_transition_survives_restart_until_sync_succeeds(self) -> None:
        """L'indicateur est persisté : après un redémarrage, l'ancienne URL est toujours servie."""
        _async_ensure_secret_webhook_id(self.hass, self.entry)
        async_register_webhook(self.hass, self.entry)
        async_unregister_webhook(self.hass, self.entry)
        self.assertEqual(self._webhooks(), {})

        # Redémarrage : pas de nouvelle génération, mais la transition reste ouverte
        self.assertFalse(_async_ensure_secret_webhook_id(self.hass, self.entry))
        async_register_webhook(self.hass, self.entry)
        self.assertIn(async_get_legacy_webhook_id(self.entry), self._webhooks())

    async def test_failed_sync_keeps_transition_open(self) -> None:
        """Télécommande en veille : la synchronisation échoue et l'ancienne URL reste active."""
        _async_ensure_secret_webhook_id(self.hass, self.entry)
        async_register_webhook(self.hass, self.entry)
        self.client.async_push_webhooks.side_effect = SevenhugsConnectionError("Remote asleep")

        injector = SmartRemoteLuaInjector(hass=self.hass, entry=self.entry, client=self.client)
        self.assertFalse(await injector.async_sync_entities([EXPOSED_ENTITY]))

        self.assertIs(self.entry.data.get(CONF_LEGACY_WEBHOOK_PENDING), True)
        self.assertIn(async_get_legacy_webhook_id(self.entry), self._webhooks())

    async def test_successful_sync_closes_transition(self) -> None:
        """Après re-provisionnement, l'ancienne URL est retirée et l'indicateur effacé."""
        _async_ensure_secret_webhook_id(self.hass, self.entry)
        async_register_webhook(self.hass, self.entry)
        secret_id = async_get_webhook_id(self.entry)

        injector = SmartRemoteLuaInjector(hass=self.hass, entry=self.entry, client=self.client)
        self.assertTrue(await injector.async_sync_entities([EXPOSED_ENTITY]))

        # Les boutons poussés pointent vers l'URL secrète
        pushed = self.client.async_push_webhooks.await_args.args[0]
        self.assertTrue(all(secret_id in str(trigger) for trigger in pushed))

        self.assertNotIn(CONF_LEGACY_WEBHOOK_PENDING, self.entry.data)
        self.assertNotIn(async_get_legacy_webhook_id(self.entry), self._webhooks())
        self.assertIn(secret_id, self._webhooks())

        legacy_req = {"domain": "light", "action": "toggle", "entity_id": EXPOSED_ENTITY}
        self.assertFalse(self.hass.webhook.has_webhook(async_get_legacy_webhook_id(self.entry)))
        resp = await async_handle_webhook(self.hass, secret_id, MockRequest(legacy_req))
        self.assertEqual(resp.status, 200)

    def test_finalize_is_noop_without_transition(self) -> None:
        """Sans transition en cours, la clôture ne modifie rien."""
        self.assertFalse(async_finalize_webhook_migration(self.hass, self.entry))
        self.assertNotIn("_skip_reload_if_options", self.runtime_data)

    # ------------------------------------------------------------------
    # Pas de rechargement intempestif
    # ------------------------------------------------------------------

    async def test_finalize_does_not_reload_integration(self) -> None:
        """La mise à jour de entry.data qui clôt la transition ne recharge pas l'intégration."""
        _async_ensure_secret_webhook_id(self.hass, self.entry)
        self.hass.config_entries.async_reload = AsyncMock()

        self.assertTrue(async_finalize_webhook_migration(self.hass, self.entry))
        await update_listener(self.hass, self.entry)
        self.hass.config_entries.async_reload.assert_not_awaited()

    async def test_options_change_still_reloads_after_finalize(self) -> None:
        """Un vrai changement d'options recharge l'intégration, même juste après la clôture."""
        _async_ensure_secret_webhook_id(self.hass, self.entry)
        self.hass.config_entries.async_reload = AsyncMock()

        async_finalize_webhook_migration(self.hass, self.entry)
        self.entry.options = {CONF_ENTITIES: [EXPOSED_ENTITY, "light.cuisine"]}
        await update_listener(self.hass, self.entry)
        self.hass.config_entries.async_reload.assert_awaited_once_with(ENTRY_ID)


if __name__ == "__main__":
    unittest.main()
