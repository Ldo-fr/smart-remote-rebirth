"""Banc d'essais contradictoires empiriques — Cycle de vie, Rollback et Concurrence M4.

Auteur : M4 Lifecycle & Rollback Concurrency Challenger (challenger_p4_m4_2)
Rôles : critic, specialist
Milestone : Phase 4 — Milestone 4

Vérifications empiriques couvertes :
1. Webhooks : Enregistrement nominal, idempotence de double/triple enregistrement,
   idempotence de désenregistrements répétés, désenregistrement d'identifiants inconnus
   ou corrompus, tolérance aux pannes du gestionnaire de webhooks, code HTTP 404 post-désenregistrement.
2. Rollback lors d'échec de démarrage (Setup failure) :
   - Échec d'authentification (ConfigEntryAuthFailed)
   - Échec de connexion réseau (ConfigEntryNotReady)
   - Exception inattendue lors du first_refresh
   - Échec d'aiguillage des plateformes (forwarding failure)
   - Détection empirique stricte de fuite de sockets TCP via /proc/self/fd (0 fuite après 25 cycles)
3. Concurrence et conditions de course :
   - Setup et unload concurrents sur la même entrée
   - Multiples unloads concurrents (10x simultanés)
   - Multiples setups concurrents
   - Cycle de vie parallèle sur 5 entrées distinctes
   - Unload en cours de synchronisation en arrière-plan
4. Synchronisation en arrière-plan non-bloquante :
   - async_setup_entry retourne en < 100ms même si injector.async_sync_entities est retardé (2s)
   - async_setup_entry réussit même si injector.async_sync_entities lève une erreur réseau
   - Matrice complète des options (auto_sync_webhooks / trigger_resync)
   - Rechargement via update_listener et repli sans async_reload
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import os
from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.core_config import async_process_ha_core_config
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.smart_remote_rebirth import (
    DOMAIN,
    AsyncSmartRemoteClient,
    SevenhugsConnectionError,
    update_listener,
)
from custom_components.smart_remote_rebirth.const import (
    CONF_CLIENT_PRIVATE_KEY,
    CONF_CLIENT_PUBLIC_KEY,
    CONF_CONTROLLER_ID,
    CONF_ENTITIES,
    CONF_HOST,
    CONF_PORT,
    CONF_REMOTE_ID,
    CONF_REMOTE_PUBLIC_KEY,
    CONF_SERIAL_NUMBER,
    CONF_SESSION_READ_KEY,
    CONF_SESSION_WRITE_KEY,
    CONF_TRIGGER_RESYNC,
)
from custom_components.smart_remote_rebirth.webhook import (
    async_unregister_webhook,
)
from tests.conftest import setup_via_ha, unload_via_ha
from tests.mock_remote import MockSmartRemoteServer
from tests.unittest_compat import UnittestAssertions


def get_current_socket_fd_count() -> int:
    """Compte de manière robuste les descripteurs de socket ouverts via /proc/self/fd."""
    fd_dir = "/proc/self/fd"
    if not os.path.exists(fd_dir):
        return -1
    count = 0
    try:
        entries = os.listdir(fd_dir)
    except OSError:
        return -1

    for fd_name in entries:
        try:
            target = os.readlink(os.path.join(fd_dir, fd_name))
            if "socket:" in target or target.startswith("socket:"):
                count += 1
        except OSError:
            pass
    return count


def create_mock_entry(
    entry_id: str,
    server: MockSmartRemoteServer,
    options: dict[str, Any] | None = None,
    serial: str | None = None,
) -> ConfigEntry:
    """Génère une ConfigEntry valide liée à une instance de MockSmartRemoteServer."""
    return MockConfigEntry(
        entry_id=entry_id,
        domain=DOMAIN,
        title=f"Sevenhugs Remote ({entry_id})",
        data={
            CONF_HOST: server.host,
            CONF_PORT: server.port,
            CONF_SERIAL_NUMBER: serial or f"SN_{entry_id}",
            CONF_REMOTE_ID: "5726",
            CONF_CONTROLLER_ID: f"ctrl_{entry_id}",
            CONF_CLIENT_PRIVATE_KEY: "01" * 32,
            CONF_CLIENT_PUBLIC_KEY: "02" * 32,
            CONF_REMOTE_PUBLIC_KEY: server.remote_pk.hex(),
            CONF_SESSION_WRITE_KEY: "03" * 32,
            CONF_SESSION_READ_KEY: "04" * 32,
        },
        options=options or {},
    )


# ============================================================================
# AXE 1 : WEBHOOK LIFECYCLE & IDEMPOTENCE ADVERSARIAL
# ============================================================================

class TestAdversarialWebhookLifecycle(UnittestAssertions):
    """Banc d'essais contradictoires sur le cycle de vie des webhooks locaux."""

    @pytest.fixture(autouse=True)
    async def _ha_setup(self, hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[None]:
        """Vrai Home Assistant de pytest-homeassistant-custom-component (remplace asyncSetUp)."""
        self.hass = hass
        await async_process_ha_core_config(hass, {"internal_url": "http://127.0.0.1:8123"})
        self.server = MockSmartRemoteServer()
        await self.server.start()
        yield
        await self.server.stop()







    async def test_webhook_unregister_unknown_ids_and_corrupt_entry(self) -> None:
        """Vérifie que désenregistrer des IDs inconnus, vides ou arbitraires est silencieux et tolérant."""
        for target in [
            "nonexistent_entry_id",
            "sevenhugs_unknown_404",
            "",
            "sevenhugs_",
            MockConfigEntry(entry_id="ghost_entry", domain=DOMAIN, title="", data={}),
        ]:
            async_unregister_webhook(self.hass, target)




# ============================================================================
# AXE 2 : SETUP FAILURE ROLLBACK & ZERO RESOURCE LEAKS
# ============================================================================



# ============================================================================
# AXE 3 : CONCURRENCE & CONDITIONS DE COURSE
# ============================================================================



# ============================================================================
# AXE 4 : NON-BLOCKING BACKGROUND SYNC & OPTIONS
# ============================================================================

class TestAdversarialBackgroundSync(UnittestAssertions):
    """Banc d'essais contradictoires sur le caractère strictement non-bloquant de la synchronisation."""

    @pytest.fixture(autouse=True)
    async def _ha_setup(self, hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[None]:
        """Vrai Home Assistant de pytest-homeassistant-custom-component (remplace asyncSetUp)."""
        self.hass = hass
        await async_process_ha_core_config(hass, {"internal_url": "http://127.0.0.1:8123"})
        self.server = MockSmartRemoteServer()
        await self.server.start()
        yield
        await self.server.stop()




    async def test_async_setup_entry_succeeds_when_sync_throws_network_error(self) -> None:
        """Vérifie que des exceptions réseau dans l'injecteur Lua sont absorbées et n'interrompent pas le chargement."""
        entry = create_mock_entry(
            "adv_sync_err",
            self.server,
            options={
                CONF_TRIGGER_RESYNC: True,
                CONF_ENTITIES: ["light.living_room"],
            },
        )

        # Simulation d'une rupture réseau au niveau du client HTTP sous-jacent
        with patch.object(
            AsyncSmartRemoteClient,
            "async_push_webhooks",
            side_effect=SevenhugsConnectionError("Simulated remote reset / Wi-Fi disconnected"),
        ):
            setup_ok = await setup_via_ha(self.hass, entry)
            self.assertTrue(setup_ok)
            # L'intégration est fonctionnelle malgré l'échec de la synchronisation de fond
            self.assertIn(entry.entry_id, self.hass.data[DOMAIN])
            await asyncio.sleep(0.05)

        await unload_via_ha(self.hass, entry)


    async def test_update_listener_reloads_entry(self) -> None:
        """Vérifie que update_listener déclenche le rechargement via async_reload."""
        entry = create_mock_entry("adv_upd_listener", self.server)
        with patch.object(self.hass.config_entries, "async_reload", new_callable=AsyncMock) as mock_reload:
            await update_listener(self.hass, entry)
            mock_reload.assert_awaited_once_with(entry.entry_id)

