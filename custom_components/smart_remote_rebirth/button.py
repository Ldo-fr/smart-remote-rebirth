"""Plateforme Button pour l'intégration Sevenhugs Smart Remote (SR1A).

Fournit les boutons d'action diagnostique :
- SevenhugsForceSyncButton : Forcer la synchronisation immédiate de la télémétrie.
- SevenhugsPingButton : Émettre un ping /api/hello et rafraîchir la connexion.
- SevenhugsBackupConfigButton : Télécharger un dump de configuration via /api/config.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .client import SmartRemoteAuthError, SmartRemoteConnectionError
from .const import DOMAIN
from .coordinator import SmartRemoteDataUpdateCoordinator
from .entity import SmartRemoteBaseEntity
from .runtime import SmartRemoteConfigEntry

_LOGGER = logging.getLogger(__name__)

# Désactive les mises à jour en parallèle pour les entités coordinateur/boutons.
PARALLEL_UPDATES = 0

# Erreurs réseau et système interceptées lors des actions de boutons
_COMMUNICATION_ERRORS = (
    SmartRemoteConnectionError,
    TimeoutError,
    asyncio.TimeoutError,
    ConnectionError,
    OSError,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SmartRemoteConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Initialise la plateforme button à partir d'une ConfigEntry.

    Enregistre l'ensemble des boutons de diagnostic.
    """
    coordinator = entry.runtime_data.coordinator

    entities: list[ButtonEntity] = [
        SmartRemoteForceSyncButton(coordinator, entry),
        SmartRemotePingButton(coordinator, entry),
        SmartRemoteBackupConfigButton(coordinator, entry),
    ]

    async_add_entities(entities)


class SmartRemoteForceSyncButton(SmartRemoteBaseEntity, ButtonEntity):
    """Bouton pour forcer la synchronisation immédiate de la télémétrie."""

    _attr_entity_category: EntityCategory = EntityCategory.DIAGNOSTIC
    _attr_icon: str = "mdi:sync"

    def __init__(
        self,
        coordinator: SmartRemoteDataUpdateCoordinator,
        entry: ConfigEntry,
    ) -> None:
        """Initialise le bouton de synchronisation forcée."""
        super().__init__(coordinator, entry, "force_sync")

    async def async_press(self) -> None:
        """Rafraîchit la télémétrie et renvoie les boutons si une synchronisation précédente a échoué.

        Les boutons ne sont renvoyés que si une synchronisation est en attente : un renvoi supprime et
        recrée tous les boutons webhook de la télécommande (plusieurs étapes Lua par entité), inutile
        quand ils sont déjà à jour.
        """
        _LOGGER.debug("Demande de synchronisation forcée pour %s", self.entity_id or self.name)
        try:
            await self.coordinator.async_request_refresh()
        except Exception as err:
            _LOGGER.error(
                "Erreur lors de la synchronisation forcée de %s : %s",
                self.entity_id or self.name,
                err,
            )
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="force_sync_failed", translation_placeholders={"error": str(err)}
            ) from err

        if getattr(self.coordinator, "resync_pending", False) is not True:
            return

        injector = self.coordinator._get_injector()
        _LOGGER.info("Synchronisation forcée : renvoi des boutons vers %s", self.entity_id or self.name)
        if not await injector.async_sync_entities():
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="buttons_push_failed")


class SmartRemotePingButton(SmartRemoteBaseEntity, ButtonEntity):
    """Bouton pour tester la connectivité réseau et réveiller la télécommande."""

    _attr_entity_category: EntityCategory = EntityCategory.DIAGNOSTIC
    _attr_icon: str = "mdi:network-outline"

    def __init__(
        self,
        coordinator: SmartRemoteDataUpdateCoordinator,
        entry: ConfigEntry,
    ) -> None:
        """Initialise le bouton ping / reconnexion."""
        super().__init__(coordinator, entry, "ping")

    async def async_press(self) -> None:
        """Envoie une requête /api/hello et rafraîchit le coordinateur."""
        _LOGGER.debug("Émission du ping vers la télécommande (%s)", self.entry.title)
        try:
            # 1. Vérification de connectivité via l'endpoint ultra-léger /api/hello
            await self.client.async_request("GET", "/api/hello")
            # 2. Rafraîchissement des données de télémétrie
            await self.coordinator.async_request_refresh()
            _LOGGER.debug("Ping et rafraîchissement réussis pour %s", self.entry.title)
        except SmartRemoteAuthError as err:
            _LOGGER.error("Session non authentifiée lors du ping sur %s : %s", self.entry.title, err)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="ping_auth_failed", translation_placeholders={"error": str(err)}
            ) from err
        except _COMMUNICATION_ERRORS as err:
            _LOGGER.warning("Télécommande inaccessible lors du ping (%s) : %s", self.entry.title, err)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="ping_unreachable", translation_placeholders={"error": str(err)}
            ) from err
        except Exception as err:
            _LOGGER.error("Erreur inattendue lors du ping de %s : %s", self.entry.title, err, exc_info=True)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="ping_failed", translation_placeholders={"error": str(err)}
            ) from err


class SmartRemoteBackupConfigButton(SmartRemoteBaseEntity, ButtonEntity):
    """Bouton pour sauvegarder et inspecter la configuration de la télécommande."""

    _attr_entity_category: EntityCategory = EntityCategory.DIAGNOSTIC
    _attr_icon: str = "mdi:cloud-download"

    def __init__(
        self,
        coordinator: SmartRemoteDataUpdateCoordinator,
        entry: ConfigEntry,
    ) -> None:
        """Initialise le bouton de sauvegarde de configuration."""
        super().__init__(coordinator, entry, "backup_config")
        self._last_backup: dict[str, Any] | None = None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose les métadonnées de la dernière sauvegarde effectuée."""
        attrs: dict[str, Any] = {}
        if self._last_backup is not None:
            attrs["last_backup_sections"] = list(self._last_backup.keys())
            attrs["last_backup_size"] = len(self._last_backup)
        return attrs

    async def async_press(self) -> None:
        """Récupère la configuration complète de la télécommande via /api/config."""
        _LOGGER.debug("Récupération de la configuration pour %s", self.entry.title)
        try:
            config_data = await self.client.async_request("GET", "/api/config")
            self._last_backup = config_data if isinstance(config_data, dict) else {}
            # Home Assistant écrit l'état du bouton avant d'appeler async_press : sans nouvelle écriture,
            # les attributs de la sauvegarde ne seraient visibles qu'à la prochaine mise à jour.
            self.async_write_ha_state()
            _LOGGER.info(
                "Sauvegarde de configuration Smart Remote réussie pour %s (%d sections)",
                self.entry.title,
                len(self._last_backup),
            )
        except SmartRemoteAuthError as err:
            _LOGGER.error("Session non authentifiée lors du backup sur %s : %s", self.entry.title, err)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="backup_auth_failed", translation_placeholders={"error": str(err)}
            ) from err
        except _COMMUNICATION_ERRORS as err:
            _LOGGER.warning("Télécommande inaccessible lors du backup (%s) : %s", self.entry.title, err)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="backup_unreachable", translation_placeholders={"error": str(err)}
            ) from err
        except Exception as err:
            _LOGGER.error("Erreur inattendue lors de la sauvegarde de %s : %s", self.entry.title, err, exc_info=True)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="backup_failed", translation_placeholders={"error": str(err)}
            ) from err


# Alias rétro-compatibles
SevenhugsForceSyncButton = SmartRemoteForceSyncButton
SevenhugsPingButton = SmartRemotePingButton
SevenhugsBackupConfigButton = SmartRemoteBackupConfigButton
