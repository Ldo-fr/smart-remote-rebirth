"""Sauvegarde de la configuration de la télécommande dans le stockage de Home Assistant.

Deux parties :

- l'identité de la configuration active (``GET /api/config`` : ``config_id``, ``config_name`` et sa clé
  ``config_key``). L'application officielle l'envoyait par ``PUT /api/config`` pour rattacher une
  télécommande neuve à une configuration existante, dont le contenu venait du cloud Sevenhugs, fermé :
  elle ne permet plus de restaurer les écrans, et sert seulement de trace ;
- les écrans (``screens``) : ordre, noms et visibilité du carrousel, que le service ``restore_screens``
  réécrit sur la télécommande.

La clé est un secret : elle reste dans un fichier privé de ``.storage`` et n'apparaît ni dans les
attributs ni dans les diagnostics.
"""

from __future__ import annotations

from typing import Any, NotRequired, TypedDict

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

STORAGE_VERSION = 1


class ScreensBackup(TypedDict):
    """Écrans sauvegardés (``AsyncSmartRemoteClient.async_export_screens``).

    Les sauvegardes faites avant la 0.12 contiennent aussi les grilles 6x12 (``custom_ui``), ignorées.
    """

    carousel_order: list[dict[str, Any]]


class ConfigBackup(TypedDict):
    """Configuration sauvegardée. ``screens`` manque dans les sauvegardes faites avant la 0.11."""

    saved_at: str
    config_id: str
    config_name: str | None
    config_key: str
    screens: NotRequired[ScreensBackup]


def _store(hass: HomeAssistant, entry_id: str) -> Store[ConfigBackup]:
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.config_backup", private=True)


def parse_config_info(data: Any) -> ConfigBackup | None:
    """Sauvegarde tirée de la réponse de ``GET /api/config``, ou None si elle est inexploitable."""
    if not isinstance(data, dict):
        return None
    config_id, config_key = data.get("config_id"), data.get("config_key")
    if not isinstance(config_id, str) or not config_id or not isinstance(config_key, str) or not config_key:
        return None
    config_name = data.get("config_name")
    return ConfigBackup(
        saved_at=dt_util.utcnow().isoformat(),
        config_id=config_id,
        config_name=config_name if isinstance(config_name, str) else None,
        config_key=config_key,
    )


async def async_save_backup(hass: HomeAssistant, entry_id: str, backup: ConfigBackup) -> None:
    """Enregistre la sauvegarde, en remplaçant la précédente."""
    await _store(hass, entry_id).async_save(backup)


async def async_load_backup(hass: HomeAssistant, entry_id: str) -> ConfigBackup | None:
    """Dernière sauvegarde enregistrée, ou None."""
    return await _store(hass, entry_id).async_load()


async def async_remove_backup(hass: HomeAssistant, entry_id: str) -> None:
    """Supprime la sauvegarde (suppression de l'intégration)."""
    await _store(hass, entry_id).async_remove()
