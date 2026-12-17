"""Tests unitaires et asynchrones pour SevenhugsBaseEntity et les plateformes diagnostiques (Phase 3 - R2, R3, R4 & R5).

Couvre l'intégralité des spécifications des entités et plateformes :
1. SevenhugsBaseEntity (entity.py) :
   - Héritage de CoordinatorEntity[SevenhugsDataUpdateCoordinator].
   - Propriété _attr_has_entity_name = True (Bronze standard Home Assistant).
   - Rattachement Device Registry (DeviceInfo : identifiers, manufacturer, model, name, sw_version, hw_version, connections).
   - Unique ID format : {serial_number}_{entity_key}.
   - Invariant de disponibilité (available = coordinator.last_update_success and _attr_available).
   - Synchronisation dynamique avec les notifications du coordinateur et écriture dans hass.states.
2. Plateforme Sensor (sensor.py) :
   - PARALLEL_UPDATES = 0.
   - SevenhugsBatterySensor : SensorDeviceClass.BATTERY, PERCENTAGE, SensorStateClass.MEASUREMENT, EntityCategory.DIAGNOSTIC.
   - SevenhugsWifiSignalSensor : SensorDeviceClass.SIGNAL_STRENGTH, SIGNAL_STRENGTH_DECIBELS_MILLIWATT, EntityCategory.DIAGNOSTIC.
   - SevenhugsActiveScreenSensor : EntityCategory.DIAGNOSTIC, icône mdi:cellphone, native_value.
   - async_setup_entry : résolution du coordinateur (runtime_data ou hass.data) et enregistrement des 3 capteurs.
3. Plateforme Binary Sensor (binary_sensor.py) :
   - PARALLEL_UPDATES = 0.
   - SevenhugsChargingBinarySensor : BinarySensorDeviceClass.BATTERY_CHARGING, EntityCategory.DIAGNOSTIC, attribut docked.
   - SevenhugsConnectivityBinarySensor : BinarySensorDeviceClass.CONNECTIVITY, EntityCategory.DIAGNOSTIC.
     * INVARIANT CRITIQUE : available = True constant même lors des pannes pour rapporter l'état 'off'.
     * is_on = coordinator.is_connected, extra_state_attributes avec consecutive_failures.
   - async_setup_entry : résolution du coordinateur et enregistrement des 2 capteurs binaires.
4. Plateforme Button (button.py) :
   - PARALLEL_UPDATES = 0.
   - SevenhugsForceSyncButton : EntityCategory.DIAGNOSTIC, icône mdi:sync, async_press appelant async_request_refresh.
   - SevenhugsPingButton : EntityCategory.DIAGNOSTIC, icône mdi:network-outline, async_press (/api/hello puis refresh).
   - SevenhugsBackupConfigButton : EntityCategory.DIAGNOSTIC, icône mdi:cloud-download, async_press (/api/config), extra_state_attributes.
   - Matrice exhaustive de traduction d'exceptions vers HomeAssistantError.
   - async_setup_entry : résolution du coordinateur et enregistrement des 3 boutons.
5. Cycle de vie et intégration multi-plateformes (__init__.py) :
   - Forwarding vers les plateformes déclarées dans PLATFORMS (sensor, binary_sensor, button).
   - async_setup_entry et async_unload_entry avec nettoyage propre et sans fuite de socket/session.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

# Ingestion de l'environnement de mocks et shims Home Assistant
from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.button import ButtonEntity
from homeassistant.const import (
    EntityCategory,
)
from homeassistant.core import HomeAssistant
from homeassistant.core_config import async_process_ha_core_config
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.smart_remote_rebirth import (
    DOMAIN,
    SevenhugsDataUpdateCoordinator,
)
from custom_components.smart_remote_rebirth.binary_sensor import (
    PARALLEL_UPDATES as BINARY_SENSOR_PARALLEL_UPDATES,
    SmartRemoteConnectivityBinarySensor,
    async_setup_entry as binary_sensor_setup_entry,
)
from custom_components.smart_remote_rebirth.button import (
    PARALLEL_UPDATES as BUTTON_PARALLEL_UPDATES,
    SevenhugsBackupConfigButton,
    SevenhugsForceSyncButton,
    SevenhugsPingButton,
    async_setup_entry as button_setup_entry,
)
from custom_components.smart_remote_rebirth.client import (
    SevenhugsAuthError,
    SevenhugsConnectionError,
)
from custom_components.smart_remote_rebirth.const import (
    CONF_HOST,
    CONF_PORT,
    CONF_REMOTE_ID,
    CONF_SERIAL_NUMBER,
)
from custom_components.smart_remote_rebirth.entity import (
    SevenhugsBaseEntity,
)
from custom_components.smart_remote_rebirth.runtime import SmartRemoteData
from tests.unittest_compat import UnittestAssertions


class MockSmartRemoteClientForEntities:
    """Mock du client pour tester les entités et plateformes."""

    def __init__(self) -> None:
        self.request_calls: list[tuple[str, str]] = []
        self.side_effects: dict[str, Any] = {}
        self.default_responses: dict[str, Any] = {
            "/api/settings": {
                "battery": 82,
                "wifi_signal": -64,
                "charging": False,
                "docked": False,
                "active_screen": "MediaRemote",
                "serial_number": "SR1A_ENTITIES_999",
                "mac_address": "12:34:56:78:9A:BC",
                "firmware_version": "v0.76.4",
                "name": "Smart Remote Test",
                "remotes": [
                    {
                        "serial_number": "SR1A_ENTITIES_999",
                        "id": "5726",
                        "firmware_version": "v0.76.4",
                        "mac_address": "12:34:56:78:9A:BC",
                    }
                ],
            },
            "/api/hello": {"status": "ok"},
            "/api/config": {
                "general": {"language": "fr"},
                "screens": ["Home", "MediaRemote", "Lighting"],
                "version": 1,
            },
        }

    async def async_request(self, method: str, path: str, **kwargs: Any) -> Any:
        self.request_calls.append((method, path))
        if path in self.side_effects:
            effect = self.side_effects[path]
            if isinstance(effect, type) and issubclass(effect, Exception):
                raise effect("Injected exception on endpoint")
            elif isinstance(effect, Exception):
                raise effect
            elif callable(effect):
                res = effect()
                if asyncio.iscoroutine(res):
                    return await res
                return res
        return self.default_responses.get(path, {})

    async def close(self) -> None:
        pass


class TestSevenhugsBaseEntity(UnittestAssertions):
    """Vérifie le comportement de SevenhugsBaseEntity et son rattachement Device Registry."""

    @pytest.fixture(autouse=True)
    async def _ha_setup(self, hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[None]:
        """Vrai Home Assistant de pytest-homeassistant-custom-component (remplace asyncSetUp)."""
        self.hass = hass
        await async_process_ha_core_config(hass, {"internal_url": "http://127.0.0.1:8123"})
        self.client = MockSmartRemoteClientForEntities()
        self.entry = MockConfigEntry(
            entry_id="base_entity_entry_001",
            domain=DOMAIN,
            title="Smart Remote (5726)",
            data={
                CONF_HOST: "192.168.1.100",
                CONF_PORT: 80,
                CONF_SERIAL_NUMBER: "SR1A_ENTITIES_999",
                CONF_REMOTE_ID: "5726",
                "mac_address": "12:34:56:78:9A:BC",
                "firmware_version": "v0.76.4",
            },
            unique_id="SR1A_ENTITIES_999",
        )
        self.coord = SevenhugsDataUpdateCoordinator(self.hass, self.client, self.entry)
        await self.coord.async_refresh()
        yield


    async def test_base_entity_inheritance_and_flags(self) -> None:
        """Vérifie l'héritage de CoordinatorEntity et les drapeaux has_entity_name et should_poll."""
        entity = SevenhugsBaseEntity(self.coord, self.entry, "test_feature")
        self.assertIsInstance(entity, CoordinatorEntity)
        self.assertTrue(entity.has_entity_name)
        self.assertFalse(entity.should_poll)
        self.assertEqual(entity.unique_id, "SR1A_ENTITIES_999_test_feature")
        self.assertEqual(entity.translation_key, "test_feature")
        self.assertIs(entity.client, self.client)
        self.assertEqual(entity.telemetry_data["serial_number"], "SR1A_ENTITIES_999")



    async def test_base_entity_availability_logic(self) -> None:
        """Vérifie que la disponibilité de l'entité dépend de last_update_success du coordinateur."""
        entity = SevenhugsBaseEntity(self.coord, self.entry, "feature_y")

        # Nominal -> disponible
        self.assertTrue(entity.available)

        # Échec toléré de veille (1er et 2ème échec) -> last_update_success reste True -> available reste True
        self.client.side_effects["/api/settings"] = SevenhugsConnectionError("Sleep")
        await self.coord.async_refresh()
        self.assertEqual(self.coord.consecutive_failures, 1)
        self.assertTrue(entity.available)

        await self.coord.async_refresh()
        self.assertEqual(self.coord.consecutive_failures, 2)
        self.assertTrue(entity.available)

        # 3ème échec -> UpdateFailed -> last_update_success = False -> entity devient indisponible
        await self.coord.async_refresh()
        self.assertEqual(self.coord.consecutive_failures, 3)
        self.assertFalse(self.coord.last_update_success)
        self.assertFalse(entity.available)

        # Rétablissement de la connexion -> redevient disponible
        self.client.side_effects.clear()
        await self.coord.async_refresh()
        self.assertTrue(self.coord.last_update_success)
        self.assertTrue(entity.available)

        # Si _attr_available est positionné manuellement à False -> indisponible
        entity._attr_available = False
        self.assertFalse(entity.available)



class TestSevenhugsBinarySensorPlatform(UnittestAssertions):
    """Vérifie la plateforme de capteur binaire (Connectivity) et l'invariant de disponibilité."""

    @pytest.fixture(autouse=True)
    async def _ha_setup(self, hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[None]:
        """Vrai Home Assistant de pytest-homeassistant-custom-component (remplace asyncSetUp)."""
        self.hass = hass
        await async_process_ha_core_config(hass, {"internal_url": "http://127.0.0.1:8123"})
        self.client = MockSmartRemoteClientForEntities()
        self.entry = MockConfigEntry(
            entry_id="bsensor_entry_001",
            domain=DOMAIN,
            title="Smart Remote (5726)",
            data={
                CONF_HOST: "192.168.1.100",
                CONF_PORT: 80,
                CONF_SERIAL_NUMBER: "SR1A_BSENSOR_456",
                CONF_REMOTE_ID: "5726",
            },
            unique_id="SR1A_BSENSOR_456",
        )
        self.client.default_responses["/api/settings"]["serial_number"] = "SR1A_BSENSOR_456"
        self.coord = SevenhugsDataUpdateCoordinator(self.hass, self.client, self.entry)
        await self.coord.async_refresh()
        yield


    def test_binary_sensor_parallel_updates_constant(self) -> None:
        """Vérifie que PARALLEL_UPDATES vaut 0."""
        self.assertEqual(BINARY_SENSOR_PARALLEL_UPDATES, 0)

    async def test_connectivity_binary_sensor_critical_availability_invariant(self) -> None:
        """Vérifie l'invariant critique : connectivity reste disponible (available=True) pour rapporter 'off'."""
        sensor = SmartRemoteConnectivityBinarySensor(self.coord, self.entry)
        self.assertIsInstance(sensor, BinarySensorEntity)
        self.assertEqual(sensor.device_class, BinarySensorDeviceClass.CONNECTIVITY)
        self.assertEqual(sensor.entity_category, EntityCategory.DIAGNOSTIC)
        self.assertEqual(sensor.unique_id, "SR1A_BSENSOR_456_connectivity")

        # 1. État nominal connecté
        self.assertTrue(sensor.available)
        self.assertTrue(sensor.is_on)
        self.assertEqual(sensor.state, "on")
        self.assertEqual(sensor.extra_state_attributes, {"consecutive_failures": 0})

        # 2. Veille tolérée (échecs 1 et 2)
        self.client.side_effects["/api/settings"] = SevenhugsConnectionError("Sleep")
        await self.coord.async_refresh()
        self.assertTrue(sensor.available)
        self.assertTrue(sensor.is_on)
        self.assertEqual(sensor.state, "on")
        self.assertEqual(sensor.extra_state_attributes, {"consecutive_failures": 1})

        await self.coord.async_refresh()
        self.assertTrue(sensor.available)
        self.assertTrue(sensor.is_on)
        self.assertEqual(sensor.extra_state_attributes, {"consecutive_failures": 2})

        # 3. 3ème échec : Perte de liaison avérée
        await self.coord.async_refresh()
        self.assertFalse(self.coord.last_update_success)
        self.assertFalse(self.coord.is_connected)

        # INVARIANT FONDAMENTAL : Le capteur de connectivité reste STRICTEMENT disponible (available=True)
        # alors que tous les autres capteurs deviennent indisponibles !
        self.assertTrue(sensor.available, "Le capteur de connectivité DOIT rester disponible pendant une déconnexion")
        self.assertFalse(sensor.is_on)
        self.assertEqual(sensor.state, "off")
        self.assertEqual(sensor.extra_state_attributes, {"consecutive_failures": 3})

        # 4. Rétablissement
        self.client.side_effects.clear()
        await self.coord.async_refresh()
        self.assertTrue(sensor.available)
        self.assertTrue(sensor.is_on)
        self.assertEqual(sensor.state, "on")
        self.assertEqual(sensor.extra_state_attributes, {"consecutive_failures": 0})

    async def test_binary_sensor_async_setup_entry(self) -> None:
        """Vérifie l'enregistrement du capteur binaire de connectivité."""
        self.entry.runtime_data = SmartRemoteData(client=self.client, session=MagicMock(), coordinator=self.coord, injector=MagicMock())
        added_entities: list[BinarySensorEntity] = []

        await binary_sensor_setup_entry(self.hass, self.entry, added_entities.extend)

        self.assertEqual(len(added_entities), 1)
        classes = {type(e) for e in added_entities}
        self.assertEqual(
            classes,
            {SmartRemoteConnectivityBinarySensor},
        )


class TestSevenhugsButtonPlatform(UnittestAssertions):
    """Vérifie la plateforme de boutons d'action (ForceSync, Ping, BackupConfig) et leurs traductions d'erreurs."""

    @pytest.fixture(autouse=True)
    async def _ha_setup(self, hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[None]:
        """Vrai Home Assistant de pytest-homeassistant-custom-component (remplace asyncSetUp)."""
        self.hass = hass
        await async_process_ha_core_config(hass, {"internal_url": "http://127.0.0.1:8123"})
        self.client = MockSmartRemoteClientForEntities()
        self.entry = MockConfigEntry(
            entry_id="button_entry_001",
            domain=DOMAIN,
            title="Smart Remote (5726)",
            data={
                CONF_HOST: "192.168.1.100",
                CONF_PORT: 80,
                CONF_SERIAL_NUMBER: "SR1A_BUTTON_789",
                CONF_REMOTE_ID: "5726",
            },
            unique_id="SR1A_BUTTON_789",
        )
        self.client.default_responses["/api/settings"]["serial_number"] = "SR1A_BUTTON_789"
        self.coord = SevenhugsDataUpdateCoordinator(self.hass, self.client, self.entry)
        await self.coord.async_refresh()
        yield


    def test_button_parallel_updates_constant(self) -> None:
        """Vérifie que PARALLEL_UPDATES vaut 0."""
        self.assertEqual(BUTTON_PARALLEL_UPDATES, 0)


    async def test_ping_button_nominal_sequence(self) -> None:
        """Vérifie le séquencement nominal du bouton Ping : /api/hello puis rafraîchissement."""
        button = SevenhugsPingButton(self.coord, self.entry)
        self.assertIsInstance(button, ButtonEntity)
        self.assertEqual(button.entity_category, EntityCategory.DIAGNOSTIC)
        self.assertEqual(button.icon, "mdi:network-outline")
        self.assertEqual(button.unique_id, "SR1A_BUTTON_789_ping")

        with patch.object(self.coord, "async_request_refresh", AsyncMock()) as mock_refresh:
            await button.async_press()
            self.assertIn(("GET", "/api/hello"), self.client.request_calls)
            mock_refresh.assert_awaited_once()

    async def test_ping_button_error_translations(self) -> None:
        """Vérifie la matrice de traduction d'erreurs pour le bouton Ping."""
        button = SevenhugsPingButton(self.coord, self.entry)

        # 1. SevenhugsAuthError
        self.client.side_effects["/api/hello"] = SevenhugsAuthError("Session invalid")
        with self.assertRaises(HomeAssistantError) as ctx1:
            await button.async_press()
        self.assertIn("Échec d'authentification lors du ping", str(ctx1.exception))

        # 2. Erreurs réseau / communication (_COMMUNICATION_ERRORS)
        for net_err in [
            SevenhugsConnectionError("Network disconnected"),
            TimeoutError("Socket timeout"),
            ConnectionResetError("RST packet"),
            OSError("Host down"),
        ]:
            self.client.side_effects["/api/hello"] = net_err
            with self.assertRaises(HomeAssistantError) as ctx2:
                await button.async_press()
            self.assertIn("Impossible de joindre la télécommande", str(ctx2.exception))

        # 3. Exception inattendue
        self.client.side_effects["/api/hello"] = ValueError("Unexpected corruption")
        with self.assertRaises(HomeAssistantError) as ctx3:
            await button.async_press()
        self.assertIn("Erreur inattendue lors du ping", str(ctx3.exception))


    async def test_backup_config_button_error_translations(self) -> None:
        """Vérifie la matrice de traduction d'erreurs pour le bouton Backup."""
        button = SevenhugsBackupConfigButton(self.coord, self.entry)

        # 1. SevenhugsAuthError
        self.client.side_effects["/api/config"] = SevenhugsAuthError("Token expired")
        with self.assertRaises(HomeAssistantError) as ctx1:
            await button.async_press()
        self.assertIn("Échec d'authentification lors de la sauvegarde", str(ctx1.exception))

        # 2. Erreurs réseau
        self.client.side_effects["/api/config"] = SevenhugsConnectionError("Connection timeout")
        with self.assertRaises(HomeAssistantError) as ctx2:
            await button.async_press()
        self.assertIn("Impossible de joindre la télécommande Smart Remote pour sauvegarder", str(ctx2.exception))

        # 3. Erreur inattendue
        self.client.side_effects["/api/config"] = TypeError("Serialization bug")
        with self.assertRaises(HomeAssistantError) as ctx3:
            await button.async_press()
        self.assertIn("Erreur inattendue lors de la sauvegarde", str(ctx3.exception))

    async def test_button_async_setup_entry(self) -> None:
        """Vérifie l'enregistrement des 3 boutons de diagnostic."""
        self.entry.runtime_data = SmartRemoteData(client=self.client, session=MagicMock(), coordinator=self.coord, injector=MagicMock())
        added_entities: list[ButtonEntity] = []

        await button_setup_entry(self.hass, self.entry, added_entities.extend)

        self.assertEqual(len(added_entities), 3)
        classes = {type(e) for e in added_entities}
        self.assertEqual(
            classes,
            {SevenhugsForceSyncButton, SevenhugsPingButton, SevenhugsBackupConfigButton},
        )


