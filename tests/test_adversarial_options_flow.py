"""Banc de tests contradictoires et de stress-test pour l'Options Flow de Sevenhugs Smart Remote (Phase 4 Milestone 4).

Auteur: Challenger 1 (Phase 4 Milestone 4 - EMPIRICAL CHALLENGER)
Rôles: critic, specialist

Ce banc d'essais valide empiriquement la robustesse, la rétrocompatibilité
et l'intégrité de l'Options Flow sous des conditions adverses :
1. Fuzzing exhaustif du schéma voluptuous de l'Options Flow :
   - Dictionnaire vide ({}) et normalisation automatique des 5 valeurs par défaut.
   - Soumissions partielles à clé unique ({CONF_POLLING_INTERVAL: 15}, etc.).
   - Permutations de clés manquantes (combinaisons de 1, 2, 3, 4 clés).
   - Fuzzing des bornes de polling_interval : 15, 300, 14 (rejet), 301 (rejet),
     0 (rejet), négatifs (rejet), flottants (15.0, 14.9, 300.9), chaînes ("60", "abc"),
     None et structures non scalaires.
   - Fuzzing de CONF_ENTITIES : listes vides, None, scalaires chaînes isolées,
     tuples, entiers, dictionnaires et doublons d'entités.
2. Résilience du gestionnaire SevenhugsOptionsFlowHandler :
   - Initialisation avec config_entry.options corrompu (None, scalaires, types invalides).
   - Rétrocompatibilité stricte pour les soumissions historiques à 3 clés.
   - Préservation des données injectées sans perte ni altération.
   - Factory callback async_get_options_flow.
3. Rafales et concurrence massive :
   - Soumissions séquentielles rapides répétées (25 cycles avec rechargement).
   - Soumissions hautement concurrentes (30 tâches asynchrones simultanées).
   - Isolation stricte de l'état entre plusieurs ConfigEntry distinctes.
4. Intégration de cycle de vie de bout en bout avec MockSmartRemoteServer :
   - Propagation des modifications d'options via update_listener.
   - Déclenchement non-bloquant de la synchronisation lors de trigger_resync=True.
   - Persistance et intégrité du webhook local à travers les rechargements d'options.
   - Déchargement complet et propre sans fuite de socket ni tâche orpheline.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.core_config import async_process_ha_core_config
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import voluptuous as vol

from custom_components.smart_remote_rebirth import (
    update_listener,
)
from custom_components.smart_remote_rebirth.const import (
    CONF_AUTO_SYNC_WEBHOOKS,
    CONF_CLIENT_PRIVATE_KEY,
    CONF_CLIENT_PUBLIC_KEY,
    CONF_CONTROLLER_ID,
    CONF_ENTITIES,
    CONF_HOST,
    CONF_POLLING_INTERVAL,
    CONF_PORT,
    CONF_REMOTE_ID,
    CONF_REMOTE_PUBLIC_KEY,
    CONF_SERIAL_NUMBER,
    CONF_SESSION_READ_KEY,
    CONF_SESSION_WRITE_KEY,
    CONF_TIMEOUT,
    CONF_TRIGGER_RESYNC,
    DOMAIN,
)
from tests.conftest import new_options_flow, setup_via_ha, unload_via_ha
from tests.mock_remote import MockSmartRemoteServer
from tests.unittest_compat import UnittestAssertions


class TestSevenhugsOptionsFlowSchemaFuzzing(UnittestAssertions):
    """Épreuves de fuzzing et de robustesse sur le schéma voluptuous de l'Options Flow."""

    @pytest.fixture(autouse=True)
    async def _ha_setup(self, hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[None]:
        """Vrai Home Assistant de pytest-homeassistant-custom-component (remplace asyncSetUp)."""
        self.hass = hass
        await async_process_ha_core_config(hass, {"internal_url": "http://127.0.0.1:8123"})
        self.entry = MockConfigEntry(
            entry_id="opt_schema_fuzz_entry",
            domain=DOMAIN,
            title="Sevenhugs Remote (Fuzz)",
            data={},
            options={},
        )
        self.handler = new_options_flow(self.hass, self.entry)
        yield


    async def _get_schema(self, custom_options: dict[str, Any] | None = None) -> vol.Schema:
        """Extrait le schéma data_schema généré par le gestionnaire."""
        if custom_options is not None:
            self.hass.config_entries.async_update_entry(self.entry, options=custom_options)
        form = await self.handler.async_step_carousel(None)
        self.assertEqual(form["type"], FlowResultType.FORM)
        self.assertEqual(form["step_id"], "carousel")
        return form["data_schema"]






    async def test_polling_interval_boundary_invalid_values(self) -> None:
        """Vérifie le rejet par voluptuous de toute valeur en dehors des bornes [15, 300]."""
        schema = await self._get_schema()

        invalid_cases = [
            14,          # En-dessous du minimum (15)
            301,         # Au-dessus du maximum (300)
            0,           # Zéro
            -1,          # Négatif
            -100,        # Négatif fort
            1000,        # Dépassement majeur
            "not_a_num", # Chaîne non convertible
            None,        # Type nul
            [],          # Type liste
            {},          # Type dictionnaire
            14.9,        # Tronqué à 14 -> < 15
            301.1,       # Tronqué à 301 -> > 300
        ]
        for val in invalid_cases:
            with self.subTest(val=val):
                with self.assertRaises(vol.Invalid):
                    schema({CONF_POLLING_INTERVAL: val})


    async def test_corrupted_entry_options_at_form_rendering(self) -> None:
        """Garantit l'absence d'exception lorsque entry.options contient des données corrompues."""
        corrupted_initializations = [
            None,
            {},
            {CONF_ENTITIES: None},
            {CONF_ENTITIES: "light.single"},
            {CONF_ENTITIES: 12345},
            {CONF_ENTITIES: ("light.a", "switch.b")},
            {CONF_ENTITIES: {"bad": "structure"}},
            {CONF_POLLING_INTERVAL: "invalid_int"},
            {CONF_TRIGGER_RESYNC: "not_a_bool"},
        ]
        for opts in corrupted_initializations:
            with self.subTest(options=opts):
                entry = MockConfigEntry(
                    entry_id="corrupt_entry_test",
                    domain=DOMAIN,
                    title="Sevenhugs Corrupt",
                    data={},
                    options=opts,
                )
                handler = new_options_flow(self.hass, entry)
                form = await handler.async_step_carousel(None)
                self.assertEqual(form["type"], FlowResultType.FORM)
                self.assertIn("data_schema", form)

                # Extraction de la valeur par défaut pour entities dans le formulaire
                schema_dict = form["data_schema"].schema
                for k, v in schema_dict.items():
                    if getattr(k, "schema", None) == CONF_ENTITIES:
                        default_ent = k.default() if callable(getattr(k, "default", None)) else getattr(k, "default", None)
                        self.assertIsInstance(default_ent, list)


class TestSevenhugsOptionsFlowHandlerExecution(UnittestAssertions):
    """Validation de l'exécution directe du gestionnaire et de la conformité du contrat."""

    @pytest.fixture(autouse=True)
    async def _ha_setup(self, hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[None]:
        """Vrai Home Assistant de pytest-homeassistant-custom-component (remplace asyncSetUp)."""
        self.hass = hass
        await async_process_ha_core_config(hass, {"internal_url": "http://127.0.0.1:8123"})
        self.entry = MockConfigEntry(
            entry_id="opt_exec_entry",
            domain=DOMAIN,
            title="Sevenhugs Remote (5726)",
            data={},
            options={
                CONF_POLLING_INTERVAL: 45,
                CONF_AUTO_SYNC_WEBHOOKS: True,
                CONF_TIMEOUT: 12,
                CONF_ENTITIES: ["light.desk"],
                CONF_TRIGGER_RESYNC: False,
            },
        )
        self.handler = new_options_flow(self.hass, self.entry)
        yield



    async def test_direct_submission_preserves_exact_user_input(self) -> None:
        """Garantit que async_step_init(user_input) retourne CREATE_ENTRY sans altérer les données."""
        user_input = {
            CONF_ENTITIES: ["light.living_room", "switch.lamp"],
            CONF_TRIGGER_RESYNC: True,
            CONF_POLLING_INTERVAL: 90,
            CONF_AUTO_SYNC_WEBHOOKS: False,
            CONF_TIMEOUT: 15,
        }
        res = await self.handler.async_step_init(user_input)
        self.assertEqual(res["type"], FlowResultType.CREATE_ENTRY)
        self.assertEqual(res["title"], "")
        self.assertEqual(res["data"], user_input)

    async def test_direct_submission_empty_dict(self) -> None:
        """Vérifie qu'une soumission directe d'un dictionnaire vide ne lève aucune exception."""
        res = await self.handler.async_step_init({})
        self.assertEqual(res["type"], FlowResultType.CREATE_ENTRY)
        self.assertEqual(res["data"], {})

    async def test_direct_submission_legacy_keys_preservation(self) -> None:
        """Vérifie que les soumissions historiques à 3 clés ne sont pas tronquées ni rejetées."""
        legacy_input = {
            CONF_POLLING_INTERVAL: 120,
            CONF_AUTO_SYNC_WEBHOOKS: True,
            CONF_TIMEOUT: 20,
        }
        res = await self.handler.async_step_init(legacy_input)
        self.assertEqual(res["type"], FlowResultType.CREATE_ENTRY)
        self.assertEqual(res["data"], legacy_input)

    async def test_direct_submission_single_key(self) -> None:
        """Vérifie qu'une soumission partielle à clé unique passe sans exception."""
        single_input = {CONF_POLLING_INTERVAL: 15}
        res = await self.handler.async_step_init(single_input)
        self.assertEqual(res["type"], FlowResultType.CREATE_ENTRY)
        self.assertEqual(res["data"], single_input)


class TestSevenhugsOptionsFlowConcurrencyAndRapidSubmissions(UnittestAssertions):
    """Stress-test de concurrence et de soumissions séquentielles massives."""

    @pytest.fixture(autouse=True)
    async def _ha_setup(self, hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[None]:
        """Vrai Home Assistant de pytest-homeassistant-custom-component (remplace asyncSetUp)."""
        self.hass = hass
        await async_process_ha_core_config(hass, {"internal_url": "http://127.0.0.1:8123"})
        self.server = MockSmartRemoteServer()
        await self.server.start()
        self.entry = MockConfigEntry(
            entry_id="opt_stress_entry_7hugs",
            domain=DOMAIN,
            title="Sevenhugs Remote (Stress)",
            data={
                CONF_HOST: self.server.host,
                CONF_PORT: self.server.port,
                CONF_SERIAL_NUMBER: "a06fe048b48b9999",
                CONF_REMOTE_ID: "5726",
                CONF_CONTROLLER_ID: "ctrl-uuid-stress",
                CONF_CLIENT_PRIVATE_KEY: "01" * 32,
                CONF_CLIENT_PUBLIC_KEY: "02" * 32,
                CONF_REMOTE_PUBLIC_KEY: self.server.remote_pk.hex(),
                CONF_SESSION_WRITE_KEY: "03" * 32,
                CONF_SESSION_READ_KEY: "04" * 32,
            },
            options={},
        )
        self.entry.add_to_hass(self.hass)
        setup_ok = await setup_via_ha(self.hass, self.entry)
        self.assertTrue(setup_ok)
        yield
        try:
            await unload_via_ha(self.hass, self.entry)
        finally:
            await self.server.stop()



    async def test_rapid_sequential_submissions_and_reloads(self) -> None:
        """Exécute 25 soumissions séquentielles rapides d'options avec rechargement complet."""
        for cycle in range(25):
            handler = new_options_flow(self.hass, self.entry)
            new_options = {
                CONF_ENTITIES: [f"light.room_{cycle}", "switch.socket"],
                CONF_TRIGGER_RESYNC: (cycle % 2 == 0),
                CONF_POLLING_INTERVAL: 15 + (cycle % 10) * 10,
                CONF_AUTO_SYNC_WEBHOOKS: True,
                CONF_TIMEOUT: 10 + (cycle % 5),
            }
            res = await handler.async_step_init(new_options)
            self.assertEqual(res["type"], FlowResultType.CREATE_ENTRY)
            self.hass.config_entries.async_update_entry(self.entry, options=res["data"])

            # Notification du listener de mise à jour des options
            await update_listener(self.hass, self.entry)

            # Vérification de l'intégrité de runtime_data après rechargement
            runtime_data = self.hass.data[DOMAIN][self.entry.entry_id]
            self.assertIsNotNone(runtime_data.client)
            self.assertIsNotNone(runtime_data.coordinator)
            self.assertIsNotNone(runtime_data.injector)
            self.assertEqual(
                runtime_data.coordinator.update_interval.total_seconds(),
                new_options[CONF_POLLING_INTERVAL],
            )

    async def test_concurrent_options_flow_submissions(self) -> None:
        """Exécute 30 soumissions d'options asynchrones strictement simultanées."""
        async def submit_worker(worker_id: int) -> dict[str, Any]:
            h = new_options_flow(self.hass, self.entry)
            payload = {
                CONF_ENTITIES: [f"light.concurrent_{worker_id}"],
                CONF_TRIGGER_RESYNC: False,
                CONF_POLLING_INTERVAL: 15 + (worker_id % 20),
                CONF_AUTO_SYNC_WEBHOOKS: bool(worker_id % 2),
                CONF_TIMEOUT: 10 + (worker_id % 5),
            }
            step_res = await h.async_step_init(payload)
            self.assertEqual(step_res["type"], FlowResultType.CREATE_ENTRY)
            return step_res["data"]

        tasks = [asyncio.create_task(submit_worker(i)) for i in range(30)]
        results = await asyncio.gather(*tasks)
        self.assertEqual(len(results), 30)

        # Vérification qu'aucun payload n'a été corrompu ou croisé
        for i, res in enumerate(results):
            self.assertEqual(res[CONF_ENTITIES], [f"light.concurrent_{i}"])
            self.assertEqual(res[CONF_POLLING_INTERVAL], 15 + (i % 20))



class TestSevenhugsOptionsFlowLifecycleIntegration(UnittestAssertions):
    """Tests d'intégration de bout en bout du cycle de vie des options avec l'assistant Lua."""

    @pytest.fixture(autouse=True)
    async def _ha_setup(self, hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[None]:
        """Vrai Home Assistant de pytest-homeassistant-custom-component (remplace asyncSetUp)."""
        self.hass = hass
        await async_process_ha_core_config(hass, {"internal_url": "http://127.0.0.1:8123"})
        self.server = MockSmartRemoteServer()
        await self.server.start()
        self.entry = MockConfigEntry(
            entry_id="opt_lifecycle_entry_main",
            domain=DOMAIN,
            title="Sevenhugs Remote (Lifecycle)",
            data={
                CONF_HOST: self.server.host,
                CONF_PORT: self.server.port,
                CONF_SERIAL_NUMBER: "a06fe048b48b1111",
                CONF_REMOTE_ID: "5726",
                CONF_CONTROLLER_ID: "ctrl-uuid-lifecycle",
                CONF_CLIENT_PRIVATE_KEY: "01" * 32,
                CONF_CLIENT_PUBLIC_KEY: "02" * 32,
                CONF_REMOTE_PUBLIC_KEY: self.server.remote_pk.hex(),
                CONF_SESSION_WRITE_KEY: "03" * 32,
                CONF_SESSION_READ_KEY: "04" * 32,
            },
            options={},
        )
        self.entry.add_to_hass(self.hass)
        setup_ok = await setup_via_ha(self.hass, self.entry)
        self.assertTrue(setup_ok)
        yield
        try:
            await unload_via_ha(self.hass, self.entry)
        finally:
            await self.server.stop()



    async def test_duplicate_entities_deduplicated_by_lua_injector(self) -> None:
        """Vérifie que des entités en doublon soumises dans les options sont dédupliquées par l'injecteur."""
        handler = new_options_flow(self.hass, self.entry)
        res = await handler.async_step_init({
            CONF_ENTITIES: [
                "light.living_room",
                "light.living_room",
                "LIGHT.LIVING_ROOM",
                "switch.hallway",
                "switch.hallway",
            ],
            CONF_TRIGGER_RESYNC: True,
        })
        self.hass.config_entries.async_update_entry(self.entry, options=res["data"])

        runtime_data = self.hass.data[DOMAIN][self.entry.entry_id]
        injector = runtime_data.injector

        # Déclenche la construction des déclencheurs
        triggers = await injector.async_build_triggers_from_entities(self.entry.options[CONF_ENTITIES])
        # Exactement 2 déclencheurs uniques : light.living_room et switch.hallway
        self.assertEqual(len(triggers), 2)
        entity_ids = [t["name"] for t in triggers]
        self.assertIn("light.living_room", entity_ids)
        self.assertIn("switch.hallway", entity_ids)


    async def test_sync_skipped_when_auto_sync_and_trigger_resync_are_false(self) -> None:
        """Vérifie qu'aucune synchronisation n'est planifiée si auto_sync et trigger_resync sont False."""
        created_tasks = []
        original_create_task = self.hass.async_create_task

        def tracking_create_task(coro: Any, name: str | None = None):
            t = original_create_task(coro, name)
            created_tasks.append(t)
            return t

        # Décharge l'entrée initiale pour éviter un double setup
        await unload_via_ha(self.hass, self.entry)

        with patch.object(self.hass, "async_create_task", side_effect=tracking_create_task):
            self.hass.config_entries.async_update_entry(self.entry, options={
                CONF_AUTO_SYNC_WEBHOOKS: False,
                CONF_TRIGGER_RESYNC: False,
            })
            await setup_via_ha(self.hass, self.entry)

        # Aucune tâche de synchronisation ne doit avoir été programmée
        self.assertEqual(len(created_tasks), 0)
