"""Tests de la nouvelle tentative de synchronisation des boutons au réveil de la télécommande.

Quand la télécommande est en veille, la synchronisation des boutons échoue et l'injecteur garde
l'indicateur ``pending_resync``. La synchronisation est retentée :
- quand le polling retrouve la télécommande après au moins un échec (réveil détecté) ;
- quand un appui sur un bouton de la télécommande arrive par le webhook (réveil prouvé) ;
- quand l'utilisateur appuie sur le bouton « Force sync ».
Une seule tentative à la fois, et pas de boucle de réessai si elle échoue de nouveau.
"""

from __future__ import annotations

import asyncio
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
from homeassistant.exceptions import HomeAssistantError

from custom_components.smart_remote_rebirth import SevenhugsData
from custom_components.smart_remote_rebirth.button import SmartRemoteForceSyncButton
from custom_components.smart_remote_rebirth.client import AsyncSmartRemoteClient, SevenhugsConnectionError
from custom_components.smart_remote_rebirth.const import (
    CONF_ENTITIES,
    CONF_HOST,
    CONF_PORT,
    CONF_REMOTE_ID,
    CONF_SERIAL_NUMBER,
    DOMAIN,
)
from custom_components.smart_remote_rebirth.coordinator import SmartRemoteDataUpdateCoordinator
from custom_components.smart_remote_rebirth.lua_injector import SmartRemoteLuaInjector

ENTRY_ID = "01JRESYNCONWAKETESTENTRY1"
EXPOSED_ENTITY = "light.salon"
SETTINGS = {"serial_number": "a06fe048b48b", "carousel_order": []}


class TestResyncOnWake(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self) -> None:
        self.hass = HomeAssistant()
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
            options={CONF_ENTITIES: [EXPOSED_ENTITY]},
            unique_id="a06fe048b48b",
        )
        self.hass.config_entries.async_add(self.entry)

        self.client = MagicMock(spec=AsyncSmartRemoteClient)
        self.client.keys = {CONF_REMOTE_ID: "5726"}
        self.client.async_request = AsyncMock(return_value=dict(SETTINGS))
        self.client.async_push_webhooks = AsyncMock(return_value=True)

        self.coordinator = SmartRemoteDataUpdateCoordinator(self.hass, self.client, self.entry)
        self.injector = SmartRemoteLuaInjector(hass=self.hass, entry=self.entry, client=self.client)
        self.hass.data[DOMAIN] = {
            ENTRY_ID: SevenhugsData(
                client=self.client,
                session=MagicMock(),
                coordinator=self.coordinator,
                injector=self.injector,
            )
        }

    async def _fail_initial_sync(self) -> None:
        """Simule une synchronisation échouée (télécommande en veille)."""
        self.client.async_push_webhooks.side_effect = SevenhugsConnectionError("Remote asleep")
        self.assertFalse(await self.injector.async_sync_entities())
        self.assertTrue(self.injector.pending_resync)
        self.client.async_push_webhooks.side_effect = None
        self.client.async_push_webhooks.reset_mock()

    async def _drain(self) -> None:
        """Laisse s'exécuter la tâche de nouvelle tentative éventuellement planifiée."""
        task = self.coordinator._resync_task
        if task is not None:
            await task
        await asyncio.sleep(0)

    async def _poll(self, *, fail: bool = False) -> Any:
        """Exécute un cycle de polling du coordinateur, en échec réseau ou non."""
        if fail:
            self.client.async_request.side_effect = OSError("Host unreachable")
        else:
            self.client.async_request.side_effect = None
            self.client.async_request.return_value = dict(SETTINGS)
        return await self.coordinator._async_update_data()

    # ------------------------------------------------------------------
    # Réveil détecté par le polling
    # ------------------------------------------------------------------

    async def test_reconnection_retries_pending_sync(self) -> None:
        """Échec de polling puis succès : la synchronisation en attente est retentée et réussit."""
        await self._poll()  # premier chargement : remplit le cache
        await self._fail_initial_sync()

        await self._poll(fail=True)  # télécommande endormie
        self.client.async_push_webhooks.assert_not_awaited()

        await self._poll()  # réveil
        await self._drain()

        self.client.async_push_webhooks.assert_awaited_once()
        self.assertFalse(self.injector.pending_resync)

    async def test_reconnection_without_pending_sync_does_nothing(self) -> None:
        """Sans synchronisation en attente, un réveil ne renvoie pas les boutons."""
        await self._poll()
        await self._poll(fail=True)
        await self._poll()
        await self._drain()

        self.assertIsNone(self.coordinator._resync_task)
        self.client.async_push_webhooks.assert_not_awaited()

    async def test_failed_retry_waits_for_next_wake_up(self) -> None:
        """Si la nouvelle tentative échoue, aucun réessai tant que la télécommande ne se réveille pas."""
        await self._poll()
        await self._fail_initial_sync()
        self.client.async_push_webhooks.side_effect = SevenhugsConnectionError("Still asleep")

        await self._poll(fail=True)
        await self._poll()  # réveil : 1 tentative, qui échoue
        await self._drain()
        self.assertEqual(self.client.async_push_webhooks.await_count, 1)
        self.assertTrue(self.injector.pending_resync)

        # Polls réussis sans échec intermédiaire : pas de boucle de réessai
        for _ in range(3):
            await self._poll()
            await self._drain()
        self.assertEqual(self.client.async_push_webhooks.await_count, 1)

        # Nouveau réveil : nouvelle tentative, qui réussit
        self.client.async_push_webhooks.side_effect = None
        await self._poll(fail=True)
        await self._poll()
        await self._drain()
        self.assertEqual(self.client.async_push_webhooks.await_count, 2)
        self.assertFalse(self.injector.pending_resync)

    # ------------------------------------------------------------------
    # Réveil prouvé par un appui sur la télécommande (webhook)
    # ------------------------------------------------------------------

    async def test_webhook_wake_up_retries_pending_sync(self) -> None:
        """Un appui sur un bouton de la télécommande déclenche la nouvelle tentative."""
        await self._fail_initial_sync()
        self.coordinator.async_request_refresh = AsyncMock()

        await self.coordinator.async_handle_wake_up("webhook")
        await self._drain()

        self.client.async_push_webhooks.assert_awaited_once()
        self.assertFalse(self.injector.pending_resync)

    async def test_injector_wake_up_notifications_do_not_retry(self) -> None:
        """Les notifications de réveil émises par l'injecteur lui-même ne relancent rien."""
        await self._fail_initial_sync()
        self.coordinator.async_request_refresh = AsyncMock()

        for reason in ("lua_sync", "lua_sync_clear"):
            await self.coordinator.async_handle_wake_up(reason)
        await self._drain()

        self.assertIsNone(self.coordinator._resync_task)
        self.client.async_push_webhooks.assert_not_awaited()

    async def test_single_retry_at_a_time(self) -> None:
        """Plusieurs réveils simultanés ne lancent qu'une seule tentative."""
        await self._fail_initial_sync()
        release = asyncio.Event()

        async def slow_push(*_args: Any, **_kwargs: Any) -> bool:
            await release.wait()
            return True

        self.client.async_push_webhooks.side_effect = slow_push
        self.assertTrue(self.coordinator.async_schedule_pending_resync("webhook"))
        self.assertFalse(self.coordinator.async_schedule_pending_resync("webhook"))
        self.assertFalse(self.coordinator.async_schedule_pending_resync("reconnexion"))

        release.set()
        await self._drain()
        self.client.async_push_webhooks.assert_awaited_once()

    async def test_cancel_pending_retry_on_unload(self) -> None:
        """Le déchargement annule une tentative en cours."""
        await self._fail_initial_sync()
        self.client.async_push_webhooks.side_effect = lambda *_a, **_k: asyncio.Event().wait()

        self.assertTrue(self.coordinator.async_schedule_pending_resync("webhook"))
        task = self.coordinator._resync_task
        await asyncio.sleep(0)

        await self.coordinator.async_cancel_pending_resync()
        self.assertTrue(task.done())
        self.assertIsNone(self.coordinator._resync_task)

    # ------------------------------------------------------------------
    # Bouton « Force sync »
    # ------------------------------------------------------------------

    async def test_force_sync_button_pushes_pending_buttons(self) -> None:
        """Force sync renvoie les boutons quand une synchronisation est en attente."""
        await self._fail_initial_sync()
        self.coordinator.async_request_refresh = AsyncMock()

        await SmartRemoteForceSyncButton(self.coordinator, self.entry).async_press()

        self.coordinator.async_request_refresh.assert_awaited_once()
        self.client.async_push_webhooks.assert_awaited_once()
        self.assertFalse(self.injector.pending_resync)

    async def test_force_sync_button_reports_failed_push(self) -> None:
        """Si le renvoi échoue encore, l'utilisateur voit une erreur explicite."""
        await self._fail_initial_sync()
        self.coordinator.async_request_refresh = AsyncMock()
        self.client.async_push_webhooks.side_effect = SevenhugsConnectionError("Still asleep")

        with self.assertRaises(HomeAssistantError):
            await SmartRemoteForceSyncButton(self.coordinator, self.entry).async_press()
        self.assertTrue(self.injector.pending_resync)

    async def test_force_sync_button_without_pending_only_refreshes(self) -> None:
        """Sans synchronisation en attente, Force sync ne fait que rafraîchir la télémétrie."""
        self.coordinator.async_request_refresh = AsyncMock()

        await SmartRemoteForceSyncButton(self.coordinator, self.entry).async_press()

        self.coordinator.async_request_refresh.assert_awaited_once()
        self.client.async_push_webhooks.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
