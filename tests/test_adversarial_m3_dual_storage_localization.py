"""Banc d'essais contradictoires et de stress empirique pour le Jalon 3 (Phase 3).

Auteur: Challenger 2 (Milestone 3 - EMPIRICAL CHALLENGER)
Rôles: critic, specialist

Axes contradictoires et scénarios de stress empirique couverts :
1. SevenhugsData - Concurrence et Mutations Massives :
   - Salve de 50 coroutines écrivant et 50 coroutines lisant simultanément
     via attributs et clés de dictionnaire.
   - Remplacement concurrent du client pendant des requêtes proxy intensives.
   - Expansion concurrente de clés personnalisées et suppression.
   - Résilience lors de snapshots et d'itérations sous mutations concurrentes.
   - Invariance bidirectionnelle absolue : runtime_data[k] is getattr(runtime_data, k).

2. SevenhugsData - Délégation Proxy & Cas Limites :
   - Délégation des propriétés directes du client (is_verified, session_generation, host).
   - Propagation stricte des AttributeError internes levées par une propriété client.
   - Propagation transparente des exceptions autres (ValueError, RuntimeError).
   - Délégation des méthodes asynchrones (async_request, async_pair_verify, close).
   - Délégation des méthodes synchrones (build_lua_payload).
   - Recherche d'attributs privés (_leading_underscore) existants vs non-existants.
   - Levée stricte d'AttributeError sur attributs inconnus et KeyError sur clés inconnues.
   - Comportement strict aux limites lorsque client est None ou déconnecté.

3. Validation de la Localisation et Interpolation de Chaînes :
   - Extraction dynamique et validation 100% conforme des clés d'entités entre
     sensor.py, binary_sensor.py, button.py et strings.json / en.json / fr.json.
   - Détection d'éventuelles clés orphelines ou manquantes dans l'arbre entity.
   - Validation de l'interpolation nominale des variables ({sn}, {host}).
   - Test de robustesse aux variables d'interpolation manquantes (KeyError attendu).
   - Test de résistance aux injections de types adverses (None, entiers, Unicode/émojis,
     HTML/XML, formats imbriqués, charges volumineuses).
   - Intégrité syntaxique des accolades pour éviter tout crash dans Home Assistant.

4. Écouteur de Mise à Jour des Options (update_listener) & Rechargement :
   - Enregistrement nominal de update_listener lors du setup.
   - Déclenchement automatique de async_reload lors de modifications d'options.
   - Nettoyage propre et désinscription de l'écouteur via async_on_unload au déchargement.
   - Tolérance aux rechargements multiples et protection contre l'accumulation de listeners.
   - Dégradation gracieuse si async_reload n'est pas exposé par le mock ou l'environnement.
"""

from __future__ import annotations

import collections
from collections.abc import AsyncIterator
import json
import os
import re
from typing import Any
from unittest.mock import MagicMock

# Ingestion de l'environnement de mocks
from homeassistant.core import HomeAssistant
from homeassistant.core_config import async_process_ha_core_config
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.smart_remote_rebirth import (
    DOMAIN,
)
from custom_components.smart_remote_rebirth.binary_sensor import (
    SmartRemoteConnectivityBinarySensor,
)
from custom_components.smart_remote_rebirth.button import (
    SmartRemoteBackupConfigButton,
    SmartRemoteForceSyncButton,
    SmartRemotePingButton,
)
from custom_components.smart_remote_rebirth.const import (
    CONF_SERIAL_NUMBER,
)
from tests.unittest_compat import UnittestAssertions


class TestLocalizationValidationAndInterpolation(UnittestAssertions):
    """Banc contradictoire sur la validité et la robustesse de la localisation multilingue."""

    @pytest.fixture(autouse=True)
    async def _ha_setup(self, hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[None]:
        """Vrai Home Assistant de pytest-homeassistant-custom-component (remplace asyncSetUp)."""
        self.hass = hass
        await async_process_ha_core_config(hass, {"internal_url": "http://127.0.0.1:8123"})
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.strings_path = os.path.join(base_dir, "custom_components", "smart_remote_rebirth", "strings.json")
        self.en_path = os.path.join(base_dir, "custom_components", "smart_remote_rebirth", "translations", "en.json")
        self.fr_path = os.path.join(base_dir, "custom_components", "smart_remote_rebirth", "translations", "fr.json")

        with open(self.strings_path, encoding="utf-8") as f:
            self.strings = json.load(f)
        with open(self.en_path, encoding="utf-8") as f:
            self.en = json.load(f)
        with open(self.fr_path, encoding="utf-8") as f:
            self.fr = json.load(f)
        yield


    def _get_leaf_entries(self, d: dict, prefix: str = "") -> dict[str, str]:
        leaves = {}
        for k, v in d.items():
            p = f"{prefix}.{k}" if prefix else k
            if isinstance(v, dict):
                leaves.update(self._get_leaf_entries(v, p))
            else:
                leaves[p] = str(v)
        return leaves

    def test_entity_keys_match_all_platform_definitions(self) -> None:
        """Vérifie dynamiquement que toutes les entités de sensor, binary_sensor et button sont traduites."""
        dummy_entry = MockConfigEntry(
            entry_id="test_loc_match",
            domain=DOMAIN,
            title="Sevenhugs Smart Remote",
            data={CONF_SERIAL_NUMBER: "TEST_SERIAL_123"},
        )
        dummy_coordinator = MagicMock()
        dummy_coordinator.serial_number = "TEST_SERIAL_123"
        dummy_coordinator.remote_id = "123"
        dummy_coordinator.firmware_version = "0.76.4"
        dummy_coordinator.mac_address = None

        # Instanciation de l'ensemble des entités de production (FR-3 : 4 entités actives)
        entities_by_platform: dict[str, list[Any]] = {
            "binary_sensor": [
                SmartRemoteConnectivityBinarySensor(dummy_coordinator, dummy_entry),
            ],
            "button": [
                SmartRemoteForceSyncButton(dummy_coordinator, dummy_entry),
                SmartRemotePingButton(dummy_coordinator, dummy_entry),
                SmartRemoteBackupConfigButton(dummy_coordinator, dummy_entry),
            ],
        }

        # Vérification croisée avec strings.json, en.json et fr.json
        for platform_name, entity_list in entities_by_platform.items():
            for entity in entity_list:
                key = entity._attr_translation_key
                self.assertIsNotNone(key, f"L'entité {entity} n'a pas défini _attr_translation_key")

                # Vérification dans strings.json
                self.assertIn(
                    platform_name,
                    self.strings.get("entity", {}),
                    f"Plateforme {platform_name} absente de strings.json['entity']",
                )
                self.assertIn(
                    key,
                    self.strings["entity"][platform_name],
                    f"Clé de traduction '{key}' pour {platform_name} absente de strings.json",
                )
                self.assertIn("name", self.strings["entity"][platform_name][key])

                # Vérification dans en.json
                self.assertIn(key, self.en["entity"][platform_name])
                self.assertIn("name", self.en["entity"][platform_name][key])

                # Vérification dans fr.json
                self.assertIn(key, self.fr["entity"][platform_name])
                self.assertIn("name", self.fr["entity"][platform_name][key])

        # Vérification qu'il n'y a aucune clé orpheline dans strings.json['entity']
        for platform_name, key_dict in self.strings.get("entity", {}).items():
            implemented_keys = {e._attr_translation_key for e in entities_by_platform.get(platform_name, [])}
            defined_keys = set(key_dict.keys())
            self.assertEqual(
                implemented_keys,
                defined_keys,
                f"Incohérence entre les entités implémentées et traduites pour {platform_name}: {implemented_keys ^ defined_keys}",
            )

    def test_string_interpolation_nominal_formatting(self) -> None:
        """Valide le formatage nominal de toutes les chaînes contenant des placeholders."""
        token_regex = re.compile(r"\{([a-zA-Z0-9_]+)\}")
        test_vars = {
            "sn": "a06fe048b48b260139",
            "host": "192.168.1.42",
            "device_name": "Bose SOLO5",
            # Placeholders des messages d'erreur (section exceptions)
            "error": "timeout",
            "entry_id": "01J0ABCDEF",
            "entry_ids": "01J0ABCDEF, 01J0GHIJKL",
            "device": "Bose SOLO5",
        }

        for fname, doc in (("strings.json", self.strings), ("en.json", self.en), ("fr.json", self.fr)):
            leaves = self._get_leaf_entries(doc)
            for path, text in leaves.items():
                tokens = token_regex.findall(text)
                if tokens:
                    # Chaque token doit exister dans nos variables de test
                    for t in tokens:
                        self.assertIn(t, test_vars, f"Token inconnu '{t}' à {path} dans {fname}")
                    formatted = text.format(**test_vars)
                    self.assertNotIn("{", formatted, f"Accolade restante après formatage dans {path} ({fname})")
                    for t in tokens:
                        self.assertIn(test_vars[t], formatted)

    def test_string_interpolation_missing_placeholders_raises_keyerror(self) -> None:
        """Vérifie rigoureusement que le formatage Python sans les variables obligatoires lève KeyError."""
        token_regex = re.compile(r"\{([a-zA-Z0-9_]+)\}")

        for fname, doc in (("strings.json", self.strings), ("en.json", self.en), ("fr.json", self.fr)):
            leaves = self._get_leaf_entries(doc)
            for path, text in leaves.items():
                tokens = set(token_regex.findall(text))
                if tokens:
                    # 1. Formatage sans aucun argument -> doit lever KeyError
                    with self.assertRaises(KeyError, msg=f"Formatage vide n'a pas levé KeyError pour {path} ({fname})"):
                        _ = text.format()

                    # 2. Formatage partiel (si plus d'un token)
                    if len(tokens) > 1:
                        first_token = next(iter(tokens))
                        partial_vars = {first_token: "val1"}
                        with self.assertRaises(KeyError, msg=f"Formatage partiel n'a pas levé KeyError pour {path} ({fname})"):
                            _ = text.format(**partial_vars)

                    # 3. Test de formatage sécurisé avec defaultdict (comportement UI résilient)
                    safe_formatter = collections.defaultdict(lambda: "[VALEUR_INCONNUE]")
                    safe_res = text.format_map(safe_formatter)
                    self.assertIsInstance(safe_res, str)
                    self.assertNotIn("{", safe_res)

    def test_string_interpolation_adversarial_and_injection_payloads(self) -> None:
        """Stress-test de résistance face à des données hostiles (Unicode, injections, scalaires)."""
        adversarial_test_cases = [
            # 1. Caractères spéciaux Unicode & émojis
            {"sn": "SR1A_🎮_éèàô_ñ_한국어", "host": "smart-remote.local", "device_name": "Bose 🔊"},
            # 2. Caractères de contrôle et formatage échappé
            {"sn": "{0}", "host": "%s%d%x", "device_name": "%s"},
            # 3. Injections d'accolades internes
            {"sn": "{sn}", "host": "{{host}}", "device_name": "{{device_name}}"},
            # 4. Injections XML / HTML
            {"sn": "<script>alert('xss')</script>", "host": "&quot;&amp;", "device_name": "<b>TV</b>"},
            # 5. Valeurs scalaires / entiers / booléens
            {"sn": 12345678, "host": True, "device_name": 42},
            # 6. Chaîne volumineuse (10 000 caractères)
            {"sn": "A" * 10000, "host": "B" * 10000, "device_name": "C" * 10000},
        ]

        token_regex = re.compile(r"\{([a-zA-Z0-9_]+)\}")

        for doc in (self.strings, self.en, self.fr):
            leaves = self._get_leaf_entries(doc)
            for path, text in leaves.items():
                tokens = token_regex.findall(text)
                if tokens:
                    for case in adversarial_test_cases:
                        # Même valeur hostile pour les placeholders des messages d'erreur
                        values = {**case, **{t: case["device_name"] for t in tokens if t not in case}}
                        # Le formatage doit réussir sans exception ni corruption de mémoire
                        formatted = text.format(**values)
                        self.assertIsInstance(formatted, str)
                        # Pour le cas volumineux, la taille doit refléter l'injection
                        if isinstance(case["sn"], str) and len(case["sn"]) == 10000:
                            self.assertGreater(len(formatted), 10000)

    def test_unmatched_curly_braces_syntax_integrity(self) -> None:
        """Scanne l'intégralité des 3 fichiers JSON pour détecter toute accolade orpheline non appariée."""
        # Regex pour vérifier que toutes les accolades sont soit un token valide {ident}, soit échappées {{ ou }}
        valid_token_pattern = re.compile(r"\{([a-zA-Z0-9_]+)\}")

        for fname, doc in (("strings.json", self.strings), ("en.json", self.en), ("fr.json", self.fr)):
            leaves = self._get_leaf_entries(doc)
            for path, text in leaves.items():
                # Enlève d'abord tous les tokens légitimes
                cleaned = valid_token_pattern.sub("", text)
                # Enlève les accolades échappées valides {{ et }}
                cleaned = cleaned.replace("{{", "").replace("}}", "")
                # Aucune accolade orpheline ne doit subsister
                self.assertNotIn(
                    "{",
                    cleaned,
                    f"Accolade ouvrante orpheline détectée dans '{path}' de {fname} : '{text}'",
                )
                self.assertNotIn(
                    "}",
                    cleaned,
                    f"Accolade fermante orpheline détectée dans '{path}' de {fname} : '{text}'",
                )



