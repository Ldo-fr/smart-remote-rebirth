"""Données d'exécution d'une télécommande chargée, rangées dans ``entry.runtime_data``."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

if TYPE_CHECKING:
    import aiohttp

    from .client import AsyncSmartRemoteClient
    from .coordinator import SmartRemoteDataUpdateCoordinator
    from .lua_injector import SmartRemoteLuaInjector


@dataclass(eq=False)
class SmartRemoteData:
    """Client, coordinateur et état d'exécution d'une télécommande."""

    client: AsyncSmartRemoteClient
    session: aiohttp.ClientSession
    coordinator: SmartRemoteDataUpdateCoordinator
    injector: SmartRemoteLuaInjector
    webhook_id: str | None = None
    # Options telles qu'au setup : une option « à usage unique » n'est effacée que si l'utilisateur
    # ne les a pas modifiées entre-temps (cf. entry_updates)
    options_at_setup: dict[str, Any] | None = None
    # Options attendues après une mise à jour interne de l'entrée, qui ne doit pas recharger
    skip_reload_if_options: dict[str, Any] | None = None
    # Synchronisation des boutons lancée en arrière-plan au setup
    sync_task: asyncio.Task[Any] | None = None


type SmartRemoteConfigEntry = ConfigEntry[SmartRemoteData]


def get_runtime_data(hass: HomeAssistant, entry_id: str) -> SmartRemoteData | None:
    """Données d'exécution de la télécommande, ou None si elle n'est pas (ou plus) chargée.

    Disponibles dès le début du setup, avant que l'entrée ne passe à l'état LOADED.
    """
    entry = hass.config_entries.async_get_entry(entry_id)
    # ConfigEntry déclare runtime_data sans valeur : l'attribut n'existe qu'une fois affecté,
    # et Home Assistant le supprime après le déchargement
    runtime_data = getattr(entry, "runtime_data", None)
    return runtime_data if isinstance(runtime_data, SmartRemoteData) else None
