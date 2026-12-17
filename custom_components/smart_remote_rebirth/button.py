"""Plateforme Button pour l'intégration Sevenhugs Smart Remote (SR1A).

Fournit les boutons d'action diagnostique :
- SevenhugsForceSyncButton : Forcer la synchronisation immédiate de la télémétrie.
- SevenhugsPingButton : Émettre un ping /api/hello et rafraîchir la connexion.
- SevenhugsBackupConfigButton : Sauvegarder la configuration (/api/config) dans le stockage de Home Assistant.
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

from .backup import ConfigBackup, ScreensBackup, async_load_backup, async_save_backup, parse_config_info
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
        if injector is None:
            return
        _LOGGER.info("Synchronisation forcée : renvoi des boutons vers %s", self.entity_id or self.name)
        if not await injector.async_sync_entities():
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="buttons_push_failed")


class SmartRemotePingButton(SmartRemoteBaseEntity, ButtonEntity):
    """Bouton pour tester la connectivité réseau et réveiller la télécommande.

    Désactivé par défaut : le capteur de connectivité et « Forcer la synchronisation » couvrent l'usage
    courant ; ce bouton ne sert qu'au dépannage.
    """

    _attr_entity_category: EntityCategory = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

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

    def __init__(
        self,
        coordinator: SmartRemoteDataUpdateCoordinator,
        entry: ConfigEntry,
    ) -> None:
        """Initialise le bouton de sauvegarde de configuration."""
        super().__init__(coordinator, entry, "backup_config")
        self._last_backup: ConfigBackup | None = None

    async def async_added_to_hass(self) -> None:
        """Affiche la dernière sauvegarde enregistrée, y compris après un redémarrage."""
        await super().async_added_to_hass()
        self._last_backup = await async_load_backup(self.hass, self.entry.entry_id)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Identité de la configuration et nombre d'écrans sauvegardés (jamais la clé)."""
        if self._last_backup is None:
            return {}
        screens = self._last_backup.get("screens")
        return {
            "config_id": self._last_backup["config_id"],
            "config_name": self._last_backup["config_name"],
            "saved_at": self._last_backup["saved_at"],
            # Sauvegarde antérieure à la 0.11 : pas d'écrans, restore_screens la refusera
            "screens": len(screens["carousel_order"]) if screens else 0,
            "custom_layouts": len(screens["custom_ui"]) if screens else 0,
        }

    async def async_press(self) -> None:
        """Récupère la configuration et les écrans de la télécommande et les enregistre dans Home Assistant."""
        _LOGGER.debug("Récupération de la configuration pour %s", self.entry.title)
        try:
            backup = parse_config_info(await self.client.async_request("GET", "/api/config"))
            if backup is not None:
                exported = await self.client.async_export_screens()
                backup["screens"] = ScreensBackup(
                    carousel_order=exported["carousel_order"], custom_ui=exported["custom_ui"]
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

        if backup is None:
            _LOGGER.warning("Réponse de /api/config sans identifiant ni clé de configuration pour %s", self.entry.title)
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="backup_invalid")

        await async_save_backup(self.hass, self.entry.entry_id, backup)
        self._last_backup = backup
        # Home Assistant écrit l'état du bouton avant d'appeler async_press : sans nouvelle écriture,
        # les attributs de la sauvegarde ne seraient visibles qu'à la prochaine mise à jour.
        self.async_write_ha_state()
        _LOGGER.info(
            "Configuration « %s » de %s sauvegardée dans Home Assistant",
            backup["config_name"] or backup["config_id"],
            self.entry.title,
        )


# Alias rétro-compatibles
SevenhugsForceSyncButton = SmartRemoteForceSyncButton
SevenhugsPingButton = SmartRemotePingButton
SevenhugsBackupConfigButton = SmartRemoteBackupConfigButton
