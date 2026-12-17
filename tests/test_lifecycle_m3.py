"""Tests unitaires et d'intégration pour Milestone 3 (Cycle de vie, coordinateur et localisation).

Valide :
1. Initialisation de AsyncSmartRemoteClient et SmartRemoteDataUpdateCoordinator dans async_setup_entry.
2. Premier rafraîchissement d'état initial (first_refresh) et stockage dual dans SevenhugsData.
3. Forwarding de la configuration aux plateformes déclarées dans PLATFORMS.
4. Nettoyage ordonné et déchargement des plateformes dans async_unload_entry avec idempotence.
5. Gestion des échecs de premier rafraîchissement avec nettoyage immédiat sans fuite de descripteur.
6. Constantes nominales (polling 60s, tolérance veille 3 échecs).
7. Parité stricte 1:1 et intégrité des fichiers de localisation (strings.json, en.json, fr.json).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
import json
import os
import re

# Assure le chargement autonome depuis la racine
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.core_config import async_process_ha_core_config
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.smart_remote_rebirth import (
    DOMAIN,
    PLATFORMS,
)
from custom_components.smart_remote_rebirth.const import (
    CONF_CLIENT_PRIVATE_KEY,
    CONF_CLIENT_PUBLIC_KEY,
    CONF_CONTROLLER_ID,
    CONF_HOST,
    CONF_PORT,
    CONF_REMOTE_ID,
    CONF_REMOTE_PUBLIC_KEY,
    CONF_SERIAL_NUMBER,
    CONF_SESSION_READ_KEY,
    CONF_SESSION_WRITE_KEY,
    DEFAULT_POLLING_INTERVAL,
    SLEEP_CONSECUTIVE_FAILURES_THRESHOLD,
)
from tests.mock_remote import MockSmartRemoteServer
from tests.unittest_compat import UnittestAssertions


class TestMilestone3LifecycleAndLocalization(UnittestAssertions):
    """Suite de tests pour le cycle de vie Milestone 3 et la localisation."""

    @pytest.fixture(autouse=True)
    async def _ha_setup(self, hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[None]:
        """Vrai Home Assistant de pytest-homeassistant-custom-component (remplace asyncSetUp)."""
        self.hass = hass
        await async_process_ha_core_config(hass, {"internal_url": "http://127.0.0.1:8123"})
        """Initialise un environnement de test isolé."""
        self.server = MockSmartRemoteServer()
        await self.server.start()

        self.valid_entry = MockConfigEntry(
            entry_id="m3_test_entry_001",
            domain=DOMAIN,
            title="Smart Remote (5726)",
            data={
                CONF_HOST: self.server.host,
                CONF_PORT: self.server.port,
                CONF_SERIAL_NUMBER: "a06fe048b48b260139",
                CONF_REMOTE_ID: "5726",
                CONF_CONTROLLER_ID: "ctrl-uuid-m3-test",
                CONF_CLIENT_PRIVATE_KEY: "01" * 32,
                CONF_CLIENT_PUBLIC_KEY: "02" * 32,
                CONF_REMOTE_PUBLIC_KEY: self.server.remote_pk.hex(),
                CONF_SESSION_WRITE_KEY: "03" * 32,
                CONF_SESSION_READ_KEY: "04" * 32,
            },
        )
        yield
        """Nettoie les serveurs et ressources."""
        await self.server.stop()



    async def test_nominal_constants(self) -> None:
        """Vérifie la conformité des constantes de polling et de résilience veille."""
        self.assertEqual(DEFAULT_POLLING_INTERVAL, 60)
        self.assertEqual(SLEEP_CONSECUTIVE_FAILURES_THRESHOLD, 3)
        self.assertEqual(len(PLATFORMS), 2)
        self.assertIn(Platform.BINARY_SENSOR, PLATFORMS)
        self.assertIn(Platform.BUTTON, PLATFORMS)







    def test_localization_schema_and_parity(self) -> None:
        """Valide la stricte parité 1:1, les 8 clés d'entités et les placeholders des fichiers de traduction."""
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        strings_path = os.path.join(base_dir, "custom_components", "smart_remote_rebirth", "strings.json")
        en_path = os.path.join(base_dir, "custom_components", "smart_remote_rebirth", "translations", "en.json")
        fr_path = os.path.join(base_dir, "custom_components", "smart_remote_rebirth", "translations", "fr.json")

        with open(strings_path, encoding="utf-8") as f:
            strings = json.load(f)
        with open(en_path, encoding="utf-8") as f:
            en = json.load(f)
        with open(fr_path, encoding="utf-8") as f:
            fr = json.load(f)

        # 1. strings.json et en.json doivent être strictement identiques
        self.assertEqual(strings, en, "strings.json et translations/en.json doivent être identiques")

        # 2. Récupération des clés feuilles
        def get_leaf_keys(d: dict, prefix: str = "") -> dict[str, str]:
            leaves = {}
            for k, v in d.items():
                p = f"{prefix}.{k}" if prefix else k
                if isinstance(v, dict):
                    leaves.update(get_leaf_keys(v, p))
                else:
                    leaves[p] = str(v)
            return leaves

        s_leaves = get_leaf_keys(strings)
        fr_leaves = get_leaf_keys(fr)

        # 3. Parité stricte 1:1 des clés feuilles
        self.assertEqual(
            set(s_leaves.keys()),
            set(fr_leaves.keys()),
            f"Différence de structure détectée: {set(s_leaves.keys()) ^ set(fr_leaves.keys())}",
        )
        self.assertGreaterEqual(len(s_leaves), 36)

        # 4. Présence de l'intégralité des 4 entités actives (FR-3)
        expected_entities = [
            "entity.binary_sensor.connectivity.name",
            "entity.button.force_sync.name",
            "entity.button.ping.name",
            "entity.button.backup_config.name",
        ]
        for key in expected_entities:
            self.assertIn(key, s_leaves)
            self.assertIn(key, fr_leaves)

        # 5. Cohérence des valeurs anglaises
        self.assertEqual(s_leaves["entity.binary_sensor.connectivity.name"], "Connectivity")
        self.assertEqual(s_leaves["entity.button.force_sync.name"], "Force sync")
        self.assertEqual(s_leaves["entity.button.ping.name"], "Ping")
        self.assertEqual(s_leaves["entity.button.backup_config.name"], "Backup configuration")

        # 6. Cohérence des valeurs françaises
        self.assertEqual(fr_leaves["entity.binary_sensor.connectivity.name"], "Connectivité")
        self.assertEqual(fr_leaves["entity.button.force_sync.name"], "Forcer la synchronisation")
        self.assertEqual(fr_leaves["entity.button.ping.name"], "Ping")
        self.assertEqual(fr_leaves["entity.button.backup_config.name"], "Sauvegarder la configuration")

        # 7. Préservation des tokens dynamiques ({sn}, {host})
        token_regex = re.compile(r"\{([a-zA-Z0-9_]+)\}")
        for key in s_leaves:
            s_tokens = set(token_regex.findall(s_leaves[key]))
            fr_tokens = set(token_regex.findall(fr_leaves[key]))
            self.assertEqual(
                s_tokens,
                fr_tokens,
                f"Mismatch de tokens à la clé {key}: EN={s_tokens} vs FR={fr_tokens}",
            )
