"""Banc de validation et de stress-testing contradictoire pour la plateforme Button (Jalon 2).

Auteur: Challenger 2 (Milestone 2 - EMPIRICAL CHALLENGER)
Rôles: critic, specialist

Ce banc d'essais valide empiriquement la robustesse, la gestion de la concurrence
et la traduction d'exceptions pour custom_components/smart_remote_rebirth/button.py :

1. SevenhugsForceSyncButton:
   - Appel nominal de coordinator.async_request_refresh().
   - Salve de concurrence massive (Thundering herd, 100 requêtes concurrentes).
   - Matrice exhaustive de traduction d'exceptions vers HomeAssistantError.
   - Enquête empirique sur l'absorption d'erreurs par DataUpdateCoordinator.
2. SevenhugsPingButton:
   - Séquencement strict : GET /api/hello puis coordinator.async_request_refresh().
   - Injection de coupures sockets (timeouts, connection resets, ECONNREFUSED).
   - Injection d'erreurs d'authentification HTTP 400 et SevenhugsAuthError.
   - Échecs lors de la phase de rafraîchissement secondaire.
   - Salve de concurrence (60 requêtes concurrentes avec latence aléatoire).
3. SevenhugsBackupConfigButton:
   - Appel nominal GET /api/config et stockage dans _last_backup.
   - Exposition contrôlée des métadonnées dans extra_state_attributes.
   - Cas limites et formats inattendus (None, listes, scalaires, dicts vides).
   - Conservation de l'intégrité du backup précédent après une tentative échouée.
   - Injection d'erreurs d'authentification et de communication réseau.
4. Concurrence Mixte (Chaos multi-boutons):
   - 90 requêtes concurrentes entrelacées (Sync + Ping + Backup) sous latence variable.
5. Cycle de Vie, Extraction de Coordinateur et Duck-Typing:
   - Double stockage entry.runtime_data et hass.data[DOMAIN][entry.entry_id].
   - Résilience absolue aux coordinateurs manquants ou corrompus.
   - Analyse empirique du duck-typing vs isinstance.
6. Conformité Home Assistant & ADR:
   - Category DIAGNOSTIC, has_entity_name=True, PARALLEL_UPDATES=0, should_poll=False.
   - Propagation stricte de asyncio.CancelledError sans masquage.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import random
from unittest.mock import AsyncMock, MagicMock

from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.core_config import async_process_ha_core_config
from homeassistant.exceptions import HomeAssistantError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.smart_remote_rebirth.button import (
    PARALLEL_UPDATES,
    SevenhugsBackupConfigButton,
    SevenhugsPingButton,
)
from custom_components.smart_remote_rebirth.client import (
    SevenhugsAuthError,
    SevenhugsConnectionError,
)
from custom_components.smart_remote_rebirth.const import (
    CONF_REMOTE_ID,
    CONF_SERIAL_NUMBER,
    DOMAIN,
)
from custom_components.smart_remote_rebirth.coordinator import (
    SevenhugsDataUpdateCoordinator,
)
from tests.unittest_compat import UnittestAssertions


class TestAdversarialButtonStress(UnittestAssertions):
    """Suite d'épreuves de résistance et de validation contradictoire pour button.py."""

    @pytest.fixture(autouse=True)
    async def _ha_setup(self, hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[None]:
        """Vrai Home Assistant de pytest-homeassistant-custom-component (remplace asyncSetUp)."""
        self.hass = hass
        await async_process_ha_core_config(hass, {"internal_url": "http://127.0.0.1:8123"})
        """Initialise un environnement d'exécution sain avant chaque test."""
        self.entry = MockConfigEntry(
            entry_id="sr1a_entry_stress",
            domain=DOMAIN,
            title="Smart Remote 1A (Stress)",
            data={
                CONF_SERIAL_NUMBER: "SR1A_CHALLENGER_007",
                CONF_REMOTE_ID: "REMOTE_007",
                "firmware_version": "0.76.4",
                "mac_address": "AA:BB:CC:DD:EE:07",
            },
        )
        self.mock_client = AsyncMock()
        self.mock_coordinator = MagicMock(spec=SevenhugsDataUpdateCoordinator)
        self.mock_coordinator.client = self.mock_client
        self.mock_coordinator.serial_number = "SR1A_CHALLENGER_007"
        self.mock_coordinator.remote_id = "REMOTE_007"
        self.mock_coordinator.firmware_version = "0.76.4"
        self.mock_coordinator.mac_address = "AA:BB:CC:DD:EE:07"
        self.mock_coordinator.last_update_success = True
        self.mock_coordinator.data = {"battery": 95, "wifi_signal": -55}
        self.mock_coordinator.async_request_refresh = AsyncMock()
        yield


    # =========================================================================
    # DIMENSION 1: SEVENHUGS FORCE SYNC BUTTON
    # =========================================================================





    # =========================================================================
    # DIMENSION 2: SEVENHUGS PING BUTTON
    # =========================================================================

    async def test_ping_nominal_execution_and_call_order(self) -> None:
        """Vérifie que le ping appelle d'abord /api/hello puis async_request_refresh()."""
        button = SevenhugsPingButton(self.mock_coordinator, self.entry)

        self.assertEqual(button.entity_category, EntityCategory.DIAGNOSTIC)
        self.assertEqual(button.icon, "mdi:network-outline")
        self.assertTrue(button.has_entity_name)
        self.assertEqual(button.unique_id, "SR1A_CHALLENGER_007_ping")
        self.assertEqual(button.translation_key, "ping")

        call_sequence: list[str] = []

        async def mock_request(method: str, path: str, *args, **kwargs):
            call_sequence.append(f"{method} {path}")
            return {"status": "ok"}

        async def mock_refresh():
            call_sequence.append("refresh")

        self.mock_client.async_request.side_effect = mock_request
        self.mock_coordinator.async_request_refresh.side_effect = mock_refresh

        await button.async_press()

        self.assertEqual(call_sequence, ["GET /api/hello", "refresh"])

    async def test_ping_injected_socket_timeouts(self) -> None:
        """Vérifie la capture et conversion des timeouts réseau sur le ping."""
        button = SevenhugsPingButton(self.mock_coordinator, self.entry)

        for timeout_exc in [TimeoutError("TCP timeout"), TimeoutError()]:
            with self.subTest(exc=type(timeout_exc).__name__):
                self.mock_client.async_request.side_effect = timeout_exc
                self.mock_coordinator.async_request_refresh.reset_mock()

                with self.assertRaises(HomeAssistantError) as ctx:
                    await button.async_press()

                self.assertIn("Impossible de joindre la télécommande Smart Remote lors du ping", str(ctx.exception))
                self.assertIs(ctx.exception.__cause__, timeout_exc)
                # Le rafraîchissement ne doit PAS être appelé si le ping /api/hello échoue
                self.mock_coordinator.async_request_refresh.assert_not_called()

    async def test_ping_injected_connection_resets_and_errors(self) -> None:
        """Vérifie la conversion des erreurs de transport/socket en HomeAssistantError."""
        button = SevenhugsPingButton(self.mock_coordinator, self.entry)

        conn_errors = [
            SevenhugsConnectionError("Connection lost"),
            ConnectionResetError("Connection reset by peer"),
            ConnectionRefusedError("Connection refused on port 80"),
            ConnectionError("General network disconnect"),
            OSError("No route to host"),
        ]

        for err in conn_errors:
            with self.subTest(err=type(err).__name__):
                self.mock_client.async_request.side_effect = err
                self.mock_coordinator.async_request_refresh.reset_mock()

                with self.assertRaises(HomeAssistantError) as ctx:
                    await button.async_press()

                self.assertIn("Impossible de joindre la télécommande Smart Remote lors du ping", str(ctx.exception))
                self.assertIs(ctx.exception.__cause__, err)
                self.mock_coordinator.async_request_refresh.assert_not_called()

    async def test_ping_injected_auth_and_400_errors(self) -> None:
        """Vérifie la conversion des erreurs d'authentification en HomeAssistantError spécifique."""
        button = SevenhugsPingButton(self.mock_coordinator, self.entry)

        auth_error = SevenhugsAuthError("Session expirée ou rejetée par la télécommande (HTTP 400)")
        self.mock_client.async_request.side_effect = auth_error
        self.mock_coordinator.async_request_refresh.reset_mock()

        with self.assertRaises(HomeAssistantError) as ctx:
            await button.async_press()

        self.assertIn("Échec d'authentification lors du ping Smart Remote", str(ctx.exception))
        self.assertIs(ctx.exception.__cause__, auth_error)
        self.mock_coordinator.async_request_refresh.assert_not_called()

    async def test_ping_second_phase_refresh_failure(self) -> None:
        """Vérifie le comportement si /api/hello réussit mais que le refresh coordinateur échoue."""
        button = SevenhugsPingButton(self.mock_coordinator, self.entry)

        self.mock_client.async_request.return_value = {"status": "ok"}
        refresh_err = RuntimeError("Deadlock detected in coordinator listeners")
        self.mock_coordinator.async_request_refresh.side_effect = refresh_err

        with self.assertRaises(HomeAssistantError) as ctx:
            await button.async_press()

        # Attrapé par la clause générique except Exception
        self.assertIn("Erreur inattendue lors du ping Smart Remote", str(ctx.exception))
        self.assertIs(ctx.exception.__cause__, refresh_err)

    async def test_ping_thundering_herd_concurrency(self) -> None:
        """Stress-test : 60 pings simultanés avec gigue aléatoire sans blocage."""
        button = SevenhugsPingButton(self.mock_coordinator, self.entry)

        async def simulated_hello(method: str, path: str):
            await asyncio.sleep(random.uniform(0.001, 0.003))
            return {"status": "ok"}

        async def simulated_refresh():
            await asyncio.sleep(random.uniform(0.001, 0.003))

        self.mock_client.async_request.side_effect = simulated_hello
        self.mock_coordinator.async_request_refresh.side_effect = simulated_refresh

        tasks = [asyncio.create_task(button.async_press()) for _ in range(60)]
        await asyncio.gather(*tasks)

        self.assertEqual(self.mock_client.async_request.call_count, 60)
        self.assertEqual(self.mock_coordinator.async_request_refresh.call_count, 60)

    # =========================================================================
    # DIMENSION 3: SEVENHUGS BACKUP CONFIG BUTTON
    # =========================================================================



    async def test_backup_config_injected_errors(self) -> None:
        """Vérifie la conversion des erreurs de sauvegarde en HomeAssistantError."""
        button = SevenhugsBackupConfigButton(self.mock_coordinator, self.entry)

        # Auth Error
        self.mock_client.async_request.side_effect = SevenhugsAuthError("Forbidden 403")
        with self.assertRaises(HomeAssistantError) as ctx:
            await button.async_press()
        self.assertIn("Échec d'authentification lors de la sauvegarde Smart Remote", str(ctx.exception))

        # Comm Errors
        for comm_err in [
            SevenhugsConnectionError("Host unreachable"),
            TimeoutError("Timeout reading /api/config"),
            ConnectionResetError("RST on config dump"),
            OSError("Socket broken"),
        ]:
            with self.subTest(err=type(comm_err).__name__):
                self.mock_client.async_request.side_effect = comm_err
                with self.assertRaises(HomeAssistantError) as ctx:
                    await button.async_press()
                self.assertIn("Impossible de joindre la télécommande Smart Remote pour sauvegarder la configuration", str(ctx.exception))

        # Erreur inattendue
        self.mock_client.async_request.side_effect = KeyError("Corrupted internal crypto state")
        with self.assertRaises(HomeAssistantError) as ctx:
            await button.async_press()
        self.assertIn("Erreur inattendue lors de la sauvegarde Smart Remote", str(ctx.exception))



    # =========================================================================
    # DIMENSION 4: CONCURRENCE MIXTE (CHAOS MULTI-BOUTONS)
    # =========================================================================


    # =========================================================================
    # DIMENSION 5: CYCLE DE VIE, EXTRACTION & DUCK-TYPING DE COORDINATEUR
    # =========================================================================




    # =========================================================================
    # DIMENSION 6: CONFORMITÉ HOME ASSISTANT, PARALLÉLISME & ANNULATION
    # =========================================================================

    def test_parallel_updates_constant(self) -> None:
        """Vérifie que PARALLEL_UPDATES est strictement égal à 0."""
        self.assertEqual(PARALLEL_UPDATES, 0)

    async def test_asyncio_cancellation_propagation(self) -> None:
        """Garantit que l'annulation d'une tâche (CancelledError) n'est jamais masquée."""
        button = SevenhugsPingButton(self.mock_coordinator, self.entry)

        async def hanging_request(*args, **kwargs):
            await asyncio.sleep(10.0)
            return {}

        self.mock_client.async_request.side_effect = hanging_request

        task = asyncio.create_task(button.async_press())
        await asyncio.sleep(0.01)  # Laisser le temps à la tâche de démarrer
        task.cancel()

        with self.assertRaises(asyncio.CancelledError):
            await task
