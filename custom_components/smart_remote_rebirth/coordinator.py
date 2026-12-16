"""Coordinateur de données pour Sevenhugs Smart Remote (SR1A).

Gère le polling optimiste périodique (60s), la résilience veille avec tolérance
de 3 échecs consécutifs, la mise en cache locale de télémétrie, et le réveil événementiel.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import (
    AsyncSmartRemoteClient,
    SmartRemoteAuthError,
    SmartRemoteConnectionError,
)
from .const import (
    CONF_POLLING_INTERVAL,
    CONF_REMOTE_ID,
    CONF_SERIAL_NUMBER,
    DEFAULT_NAME,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

# Paramètres normatifs du coordinateur (Phase 3)
DEFAULT_COORDINATOR_UPDATE_INTERVAL = 60
SLEEP_CONSECUTIVE_FAILURES_THRESHOLD = 3

# Tuple d'erreurs réseau tolérées lors des cycles de veille
try:
    import aiohttp
    _NETWORK_ERRORS: tuple[type[Exception], ...] = (
        SmartRemoteConnectionError,
        TimeoutError,
        asyncio.TimeoutError,
        ConnectionError,
        OSError,
        aiohttp.ClientError,
    )
except ImportError:
    _NETWORK_ERRORS = (
        SmartRemoteConnectionError,
        TimeoutError,
        asyncio.TimeoutError,
        ConnectionError,
        OSError,
    )


class SmartRemoteDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinateur de mise à jour des données pour Sevenhugs Smart Remote."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: AsyncSmartRemoteClient,
        entry: ConfigEntry,
    ) -> None:
        """Initialise le coordinateur de données."""
        self.client = client
        self.entry = entry

        # Intervalle nominal de 60s configurable via options
        polling_interval = entry.options.get(
            CONF_POLLING_INTERVAL,
            getattr(entry, "data", {}).get(CONF_POLLING_INTERVAL, DEFAULT_COORDINATOR_UPDATE_INTERVAL),
        )
        if not isinstance(polling_interval, (int, float)) or polling_interval <= 0:
            polling_interval = DEFAULT_COORDINATOR_UPDATE_INTERVAL

        unique_id = entry.unique_id or getattr(entry, "data", {}).get(CONF_SERIAL_NUMBER, entry.entry_id)

        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{unique_id}",
            update_interval=timedelta(seconds=polling_interval),
        )

        # Cache d'état local et compteur d'échecs consécutifs
        self._cached_data: dict[str, Any] = {}
        self._consecutive_failures: int = 0

        # Tâche de nouvelle tentative de synchronisation des boutons (une seule à la fois)
        self._resync_task: asyncio.Task[Any] | None = None

    # =========================================================================
    # Cycle de mise à jour et résilience de veille
    # =========================================================================

    async def _async_update_data(self) -> dict[str, Any]:
        """Interroge la télécommande et met à jour le cache de télémétrie."""
        try:
            raw_data = await self.client.async_request("GET", "/api/settings")
            if not isinstance(raw_data, dict):
                _LOGGER.debug("Réponse /api/settings non-dictionnaire reçue: %s", raw_data)
                raw_data = {}

            # Extraction et normalisation des informations matérielles
            serial_num = (
                raw_data.get("serial_number")
                or self.entry.unique_id
                or self.entry.data.get(CONF_SERIAL_NUMBER, "unknown")
            )
            remotes = raw_data.get("remotes")
            first_remote = remotes[0] if isinstance(remotes, list) and remotes else {}

            _LOGGER.debug("Télémétrie Smart Remote /api/settings reçue pour %s: %s", self.name, raw_data)

            mac_addr = (
                raw_data.get("mac_address")
                or first_remote.get("mac_address")
                or self.entry.data.get("mac_address")
            )
            fw_ver = (
                raw_data.get("firmware_version")
                or first_remote.get("firmware_version")
                or self.entry.data.get("firmware_version", "v0.76.4")
            )

            data: dict[str, Any] = {
                "connected": True,
                "serial_number": str(serial_num),
                "mac_address": str(mac_addr) if mac_addr else None,
                "firmware_version": str(fw_ver),
                "name": raw_data.get("name") or self.entry.title or DEFAULT_NAME,
                "raw_settings": raw_data,
            }

            # Réinitialisation du compteur de défaillances et mise à jour du cache.
            # Un succès après au moins un échec signifie que la télécommande vient de se réveiller :
            # c'est le moment de retenter une synchronisation des boutons restée en échec.
            recovered = self._consecutive_failures > 0
            self._consecutive_failures = 0
            self._cached_data.update(data)
            if recovered:
                self.async_schedule_pending_resync("reconnexion")
            return data

        except SmartRemoteAuthError as err:
            _LOGGER.error("Erreur d'authentification Smart Remote sur %s: %s", self.name, err)
            raise ConfigEntryAuthFailed(f"Session Smart Remote invalide ou expirée: {err}") from err

        except _NETWORK_ERRORS as err:
            self._consecutive_failures += 1

            if self._consecutive_failures < SLEEP_CONSECUTIVE_FAILURES_THRESHOLD:
                _LOGGER.debug(
                    "La télécommande est en veille (socket inaccessible, échec %d/%d): %s. Maintien du cache d'état.",
                    self._consecutive_failures,
                    SLEEP_CONSECUTIVE_FAILURES_THRESHOLD,
                    err,
                )
                if self._cached_data:
                    # Maintien optimiste de l'état sans exception
                    return dict(self._cached_data)

                # Échec lors du premier chargement initial sans cache préalable
                raise UpdateFailed(
                    f"Impossible de joindre la télécommande Smart Remote (démarrage initial): {err}"
                ) from err

            _LOGGER.warning(
                "La télécommande Smart Remote ne répond plus après %d tentatives consécutives: %s",
                self._consecutive_failures,
                err,
            )
            raise UpdateFailed(
                f"Smart Remote inaccessible après {self._consecutive_failures} échecs consécutifs: {err}"
            ) from err

        except Exception as err:
            _LOGGER.error("Erreur inattendue lors de la mise à jour de %s: %s", self.name, err, exc_info=True)
            raise UpdateFailed(f"Erreur inattendue de communication: {err}") from err

    # =========================================================================
    # Réveil événementiel
    # =========================================================================

    async def async_handle_wake_up(self, reason: str = "event") -> None:
        """Gère un événement de réveil de la télécommande (mDNS, webhook, bouton, etc.)."""
        _LOGGER.debug(
            "Réveil événementiel de la télécommande (%s). Réinitialisation des échecs et rafraîchissement immédiat.",
            reason,
        )
        self._consecutive_failures = 0
        # Un appui sur un bouton prouve que la télécommande est éveillée. Les réveils notifiés par
        # l'injecteur lui-même (lua_sync*) suivent une synchronisation réussie : rien à retenter.
        if not reason.startswith("lua_sync"):
            self.async_schedule_pending_resync(reason)
        await self.async_request_refresh()

    async def async_wake_up(self, reason: str = "event") -> None:
        """Alias pour async_handle_wake_up."""
        await self.async_handle_wake_up(reason=reason)

    # =========================================================================
    # Nouvelle tentative de synchronisation des boutons
    # =========================================================================

    def _get_injector(self) -> Any | None:
        """Retourne l'injecteur Lua de cette ConfigEntry, s'il est initialisé."""
        domain_data = getattr(self.hass, "data", {}).get(DOMAIN, {})
        runtime_data = domain_data.get(self.entry.entry_id) if isinstance(domain_data, dict) else None
        if runtime_data is None:
            return None
        injector = getattr(runtime_data, "injector", None)
        if injector is None and isinstance(runtime_data, dict):
            injector = runtime_data.get("injector")
        return injector

    @property
    def resync_pending(self) -> bool:
        """True si une synchronisation des boutons a échoué et attend le prochain réveil."""
        injector = self._get_injector()
        return bool(getattr(injector, "pending_resync", False))

    def async_schedule_pending_resync(self, reason: str) -> bool:
        """Planifie une nouvelle tentative de synchronisation des boutons si une est en attente.

        Une seule tentative à la fois ; en cas de nouvel échec, l'injecteur garde l'indicateur
        et la tentative suivante n'aura lieu qu'au prochain réveil (pas de boucle de réessai).
        Retourne True si une tentative a été planifiée.
        """
        if not self.resync_pending:
            return False
        if self._resync_task is not None and not self._resync_task.done():
            return False
        injector = self._get_injector()
        _LOGGER.info(
            "Télécommande %s réveillée (%s) : nouvelle tentative de synchronisation des boutons",
            self.name,
            reason,
        )
        self._resync_task = self.hass.async_create_task(injector.async_sync_entities())
        return True

    async def async_cancel_pending_resync(self) -> None:
        """Annule une tentative de synchronisation en cours (déchargement de l'intégration)."""
        task = self._resync_task
        self._resync_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    # =========================================================================
    # Propriétés exposées pour les entités (binary_sensor, button)
    # =========================================================================

    @property
    def is_connected(self) -> bool:
        """Retourne True si la télécommande est connectée ou en veille tolérée."""
        if not self.last_update_success:
            return False
        return self._consecutive_failures < SLEEP_CONSECUTIVE_FAILURES_THRESHOLD

    @property
    def serial_number(self) -> str:
        """Retourne le numéro de série matériel de la télécommande."""
        source = self.data if self.data is not None else self._cached_data
        return str(
            source.get("serial_number")
            or self.entry.unique_id
            or self.entry.data.get(CONF_SERIAL_NUMBER, "unknown")
        )

    @property
    def mac_address(self) -> str | None:
        """Retourne l'adresse MAC Wi-Fi de la télécommande."""
        source = self.data if self.data is not None else self._cached_data
        mac = source.get("mac_address") or self.entry.data.get("mac_address")
        return str(mac) if mac else None

    @property
    def firmware_version(self) -> str:
        """Retourne la version du firmware de la télécommande."""
        source = self.data if self.data is not None else self._cached_data
        return str(source.get("firmware_version") or self.entry.data.get("firmware_version", "v0.76.4"))

    @property
    def remote_id(self) -> str:
        """Retourne l'identifiant court à 4 chiffres de la télécommande."""
        return str(self.entry.data.get(CONF_REMOTE_ID, "5726"))

    @property
    def consecutive_failures(self) -> int:
        """Retourne le nombre actuel d'échecs de connexion consécutifs."""
        return self._consecutive_failures

    @property
    def cached_data(self) -> dict[str, Any]:
        """Retourne une copie du dictionnaire de cache en mémoire."""
        return dict(self._cached_data)


# Alias rétro-compatibles
SmartRemoteCoordinator = SmartRemoteDataUpdateCoordinator
SevenhugsDataUpdateCoordinator = SmartRemoteDataUpdateCoordinator
