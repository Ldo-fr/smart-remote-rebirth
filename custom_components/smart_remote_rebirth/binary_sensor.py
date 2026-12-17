"""Plateforme Binary Sensor pour l'intégration Smart Remote Rebirth (SR1A).

Fournit le capteur binaire diagnostique de connectivité réseau et de résilience
de veille (BinarySensorDeviceClass.CONNECTIVITY).
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import SmartRemoteDataUpdateCoordinator
from .entity import SmartRemoteBaseEntity
from .runtime import SmartRemoteConfigEntry

_LOGGER = logging.getLogger(__name__)

# Désactive les mises à jour en parallèle car les entités sont alimentées
# exclusivement par les notifications push du SmartRemoteDataUpdateCoordinator.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SmartRemoteConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Configure la plateforme binary_sensor pour Smart Remote Rebirth."""
    coordinator = entry.runtime_data.coordinator

    entities: list[BinarySensorEntity] = [
        SmartRemoteConnectivityBinarySensor(coordinator, entry),
    ]

    async_add_entities(entities)


class SmartRemoteConnectivityBinarySensor(SmartRemoteBaseEntity, BinarySensorEntity):
    """Capteur binaire indiquant l'état de connectivité réseau de la télécommande."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: SmartRemoteDataUpdateCoordinator,
        entry: ConfigEntry,
    ) -> None:
        """Initialise le capteur binaire de connectivité."""
        super().__init__(coordinator, entry, entity_key="connectivity")

    @property
    def available(self) -> bool:
        """Le capteur de connectivité reste disponible pour rapporter fidèlement l'état déconnecté."""
        return True

    @property
    def is_on(self) -> bool:
        """Retourne True si la télécommande est connectée ou en veille tolérée."""
        return bool(self.coordinator.is_connected)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Retourne le nombre d'échecs de communication consécutifs."""
        return {
            "consecutive_failures": getattr(self.coordinator, "consecutive_failures", 0),
        }


# Alias rétro-compatible
SevenhugsConnectivityBinarySensor = SmartRemoteConnectivityBinarySensor
