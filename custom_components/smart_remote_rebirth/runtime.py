"""Données d'exécution d'une télécommande chargée.

Un seul objet par ConfigEntry, rangé à la fois dans ``entry.runtime_data`` et dans
``hass.data[DOMAIN][entry_id]`` (les services et le webhook retrouvent la télécommande par son
``entry_id``).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant

from .const import DOMAIN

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


def get_runtime_data(hass: HomeAssistant, entry_id: str) -> SmartRemoteData | None:
    """Données d'exécution de la télécommande, ou None si elle n'est pas chargée."""
    return hass.data.get(DOMAIN, {}).get(entry_id)
