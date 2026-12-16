"""Composant Home Assistant Sevenhugs Smart Remote (SR1A).

Phase 4 : Initialisation, cycle de vie, coordinateur de données,
gestion des webhooks locaux, injecteur Server-Driven UI Lua et
forwarding multi-plateformes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import logging
import os
import sys
from typing import Any

import aiohttp

# Assure la disponibilité des dépendances vendorisées dans .pylib si présent
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_PYLIB_DIR = os.path.join(_BASE_DIR, ".pylib")
if os.path.isdir(_PYLIB_DIR) and _PYLIB_DIR not in sys.path:
    sys.path.insert(0, _PYLIB_DIR)

try:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.exceptions import (
        ConfigEntryAuthFailed,
        ConfigEntryNotReady,
        HomeAssistantError,
    )
    from homeassistant.helpers.aiohttp_client import async_create_clientsession
except ImportError:
    ConfigEntry = Any  # type: ignore[misc,assignment]
    HomeAssistant = Any  # type: ignore[misc,assignment]
    ConfigEntryAuthFailed = Exception  # type: ignore[misc,assignment]
    ConfigEntryNotReady = Exception  # type: ignore[misc,assignment]
    HomeAssistantError = Exception  # type: ignore[misc,assignment]

    def async_create_clientsession(*args: Any, **kwargs: Any) -> Any:
        return aiohttp.ClientSession()

from .client import (
    AsyncSmartRemoteClient,
    SevenhugsAuthError,
    SevenhugsConnectionError,
    SevenhugsError,
    SmartRemoteAuthError,
    SmartRemoteConnectionError,
    SmartRemoteError,
)
from .const import (
    CONF_AUTO_SYNC_WEBHOOKS,
    CONF_CAROUSEL_ORDER,
    CONF_DELETE_DEVICES,
    CONF_HOST,
    CONF_LEGACY_WEBHOOK_PENDING,
    CONF_PIN_HA_FIRST,
    CONF_PORT,
    CONF_TRIGGER_RESYNC,
    CONF_WEBHOOK_ID,
    CONF_WEBHOOK_SCREEN_NAME,
    DEFAULT_AUTO_SYNC_WEBHOOKS,
    DEFAULT_PIN_HA_FIRST,
    DEFAULT_PORT,
    DEFAULT_WEBHOOK_SCREEN_NAME,
    DOMAIN,
    PLATFORMS,
    SERVICE_RESTORE_CUSTOM_UI_LAYOUT,
    SERVICE_SET_CAROUSEL_ORDER,
    SERVICE_SET_CUSTOM_UI_LAYOUT,
    WEBHOOK_ID_PREFIX,
)
from .coordinator import (
    SevenhugsDataUpdateCoordinator,
    SmartRemoteCoordinator,
    SmartRemoteDataUpdateCoordinator,
)
from .custom_ui import build_custom_ui_payload, resolve_component_id_from_carousel
from .lua_injector import SevenhugsLuaInjector, SmartRemoteLuaInjector
from .webhook import (
    async_build_secret_webhook_id,
    async_register_webhook,
    async_unregister_webhook,
)

_LOGGER = logging.getLogger(__name__)

__all__ = [
    "DOMAIN",
    "PLATFORMS",
    "AsyncSmartRemoteClient",
    "SevenhugsAuthError",
    "SevenhugsConnectionError",
    "SevenhugsData",
    "SevenhugsDataUpdateCoordinator",
    "SevenhugsError",
    "SevenhugsLuaInjector",
    "SmartRemoteAuthError",
    "SmartRemoteConnectionError",
    "SmartRemoteCoordinator",
    "SmartRemoteData",
    "SmartRemoteDataUpdateCoordinator",
    "SmartRemoteError",
    "SmartRemoteLuaInjector",
    "async_setup",
    "async_setup_entry",
    "async_unload_entry",
    "update_listener",
]


class SmartRemoteData(dict):
    """Conteneur des données d'exécution de la télécommande.

    Garantit la compatibilité ascendante et descendante totale (Phases 1, 2, 3 et 4) :
    - Accès attribut direct : runtime_data.client, runtime_data.session, runtime_data.coordinator,
      runtime_data.webhook_id, runtime_data.injector
    - Accès dictionnaire : runtime_data["client"], runtime_data["session"], runtime_data["coordinator"],
      runtime_data["webhook_id"], runtime_data["injector"]
    - Délégation transparente d'attributs proxy vers client (ex. runtime_data.host)
    - Synchronisation bidirectionnelle automatique entre dictionnaire et attributs
    """

    def __init__(
        self,
        client: AsyncSmartRemoteClient,
        session: aiohttp.ClientSession,
        coordinator: Any | None = None,
        webhook_id: str | None = None,
        injector: Any | None = None,
    ) -> None:
        super().__init__({
            "client": client,
            "session": session,
            "coordinator": coordinator,
            "webhook_id": webhook_id,
            "injector": injector,
        })
        self.client = client
        self.session = session
        self.coordinator = coordinator
        self.webhook_id = webhook_id
        self.injector = injector

    def __setitem__(self, key: str, value: Any) -> None:
        super().__setitem__(key, value)
        if key in ("client", "session", "coordinator", "webhook_id", "injector"):
            super().__setattr__(key, value)

    def __setattr__(self, name: str, value: Any) -> None:
        super().__setattr__(name, value)
        if name in ("client", "session", "coordinator", "webhook_id", "injector"):
            super().__setitem__(name, value)

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError:
            pass

        client = getattr(self, "client", None)
        if client is not None:
            return getattr(client, name)

        raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")


# Alias rétro-compatible
SevenhugsData = SmartRemoteData


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Initialise le composant Smart Remote Rebirth (mode déclaratif YAML non supporté, UI uniquement)."""
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Initialise l'intégration Smart Remote Rebirth à partir d'une ConfigEntry."""
    host = entry.data[CONF_HOST]
    port = entry.data.get(CONF_PORT, DEFAULT_PORT)
    target_host = f"{host}:{port}" if port and port != 80 else host

    # ClientSession asynchrone dédiée managed par Home Assistant
    session = async_create_clientsession(
        hass,
        verify_ssl=False,
        auto_cleanup=False,
    )

    client = AsyncSmartRemoteClient(
        host=target_host,
        session=session,
        keys=dict(entry.data),
    )

    # Coordinateur de données (Requirement R1 & R4)
    coordinator = SmartRemoteDataUpdateCoordinator(hass, client, entry)

    # Injecteur Server-Driven UI Lua (Phase 4 / Requirement R2)
    injector = SmartRemoteLuaInjector(hass, entry, client)

    # Double stockage préalable : hass.data (requis par R1) et entry.runtime_data (HA 2024+)
    # Permet à async_unload_entry de nettoyer proprement les ressources si first_refresh échoue
    runtime_data = SmartRemoteData(
        client=client,
        session=session,
        coordinator=coordinator,
        injector=injector,
    )
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = runtime_data
    if hasattr(entry, "runtime_data"):
        entry.runtime_data = runtime_data

    # Premier rafraîchissement d'état initial, webhook, écouteur d'options, aiguillage des plateformes et sync
    try:
        # Migration : attribue un identifiant de webhook secret (non devinable) aux entrées qui n'en ont pas.
        # Les boutons déjà poussés sur la télécommande pointent vers l'ancienne URL : ils sont
        # re-provisionnés par une synchronisation forcée plus bas, même si auto_sync_webhooks est désactivé,
        # et à chaque démarrage tant que la transition n'est pas close (télécommande en veille).
        webhook_id_migrated = _async_ensure_secret_webhook_id(hass, entry)
        entry_data = getattr(entry, "data", None)
        legacy_webhook_pending = isinstance(entry_data, Mapping) and entry_data.get(CONF_LEGACY_WEBHOOK_PENDING) is True

        # Enregistrement du webhook local sécurisé (Phase 4 / Requirement R1)
        webhook_id = async_register_webhook(hass, entry)
        runtime_data.webhook_id = webhook_id
        runtime_data["webhook_id"] = webhook_id

        await coordinator.async_config_entry_first_refresh()
        if not getattr(coordinator, "last_update_success", True):
            exc = getattr(coordinator, "last_exception", None)
            if isinstance(exc, ConfigEntryAuthFailed):
                raise exc
            raise ConfigEntryNotReady(f"Initial refresh failed: {exc}")

        # Écouteur de rechargement lors de la modification des options
        setup_options = getattr(entry, "options", None)
        runtime_data["_options_at_setup"] = dict(setup_options) if isinstance(setup_options, Mapping) else {}
        if hasattr(entry, "add_update_listener") and hasattr(entry, "async_on_unload"):
            entry.async_on_unload(entry.add_update_listener(update_listener))

        # Forward entry setups vers PLATFORMS (sensor, binary_sensor, button)
        if PLATFORMS and hasattr(hass, "config_entries") and hasattr(hass.config_entries, "async_forward_entry_setups"):
            await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

        # Synchronisation en arrière-plan non-bloquante des entités vers la télécommande (Phase 4 / R2, R3, R4)
        raw_options = getattr(entry, "options", None)
        options = dict(raw_options) if isinstance(raw_options, Mapping) else {}
        delete_devices = options.get(CONF_DELETE_DEVICES)
        if isinstance(delete_devices, (list, tuple, set)) and delete_devices:
            coord_data = getattr(coordinator, "data", None)
            raw_settings = coord_data.get("raw_settings", {}) if isinstance(coord_data, Mapping) else {}
            carousel = raw_settings.get("carousel_order", []) if isinstance(raw_settings, Mapping) else []
            if isinstance(carousel, list) and carousel:
                present_ids = {
                    str(item.get("id"))
                    for item in carousel
                    if isinstance(item, Mapping) and item.get("id")
                }
                pending_deletes = [d for d in delete_devices if d in present_ids]
            else:
                pending_deletes = list(delete_devices)

            if pending_deletes:
                try:
                    _LOGGER.info(
                        "Suppression de %d appareil(s)/groupe(s) sur la télécommande : %s",
                        len(pending_deletes),
                        pending_deletes,
                    )
                    await client.async_delete_remote_items(pending_deletes)
                    if hasattr(coordinator, "async_request_refresh"):
                        await coordinator.async_request_refresh()
                except Exception as del_err:
                    _LOGGER.warning("Erreur lors de la suppression d'appareils sur la télécommande: %s", del_err)

        auto_sync = options.get(CONF_AUTO_SYNC_WEBHOOKS, DEFAULT_AUTO_SYNC_WEBHOOKS)
        trigger_resync = options.get(CONF_TRIGGER_RESYNC, False) or webhook_id_migrated or legacy_webhook_pending
        carousel_order_opt = options.get(CONF_CAROUSEL_ORDER)
        if isinstance(carousel_order_opt, list) and carousel_order_opt and not (trigger_resync or auto_sync):
            try:
                wh_name = options.get(CONF_WEBHOOK_SCREEN_NAME, DEFAULT_WEBHOOK_SCREEN_NAME)
                pin_first = options.get(CONF_PIN_HA_FIRST, DEFAULT_PIN_HA_FIRST)
                await client.async_update_carousel_order(
                    carousel_order_opt,
                    webhook_screen_name=str(wh_name) if isinstance(wh_name, str) else DEFAULT_WEBHOOK_SCREEN_NAME,
                    pin_ha_first=bool(pin_first) if isinstance(pin_first, bool) else DEFAULT_PIN_HA_FIRST,
                )
                if hasattr(coordinator, "async_request_refresh"):
                    await coordinator.async_request_refresh()
            except Exception as car_err:
                _LOGGER.warning("Erreur lors de la mise à jour de l'ordre du carrousel: %s", car_err)

        if trigger_resync or auto_sync:
            _LOGGER.info(
                "Planification de la synchronisation des entités en arrière-plan pour %s (trigger_resync=%s, auto_sync=%s)",
                entry.entry_id,
                trigger_resync,
                auto_sync,
            )
            if hasattr(hass, "async_create_task"):
                sync_task = hass.async_create_task(injector.async_sync_entities())
            else:
                sync_task = asyncio.create_task(injector.async_sync_entities())
            runtime_data["_sync_task"] = sync_task

        _async_register_services(hass)

    except Exception:
        await async_unload_entry(hass, entry)
        raise

    return True


def _async_ensure_secret_webhook_id(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Génère et persiste un identifiant de webhook secret si la ConfigEntry n'en possède pas.

    Retourne True si un nouvel identifiant a été attribué (les boutons de la télécommande
    doivent alors être re-provisionnés avec la nouvelle URL).
    """
    data = getattr(entry, "data", None)
    if not isinstance(data, Mapping):
        return False
    current = data.get(CONF_WEBHOOK_ID)
    if isinstance(current, str) and current.startswith(WEBHOOK_ID_PREFIX):
        return False

    new_data = {**data, CONF_WEBHOOK_ID: async_build_secret_webhook_id(entry.entry_id)}
    # Clé absente = entrée créée par une version antérieure : des boutons pointent peut-être déjà vers
    # l'ancienne URL, qui reste servie jusqu'au re-provisionnement. Clé à None = nouvel appairage.
    if CONF_WEBHOOK_ID not in data:
        new_data[CONF_LEGACY_WEBHOOK_PENDING] = True
    config_entries = getattr(hass, "config_entries", None)
    if config_entries is not None and hasattr(config_entries, "async_update_entry"):
        config_entries.async_update_entry(entry, data=new_data)
    else:
        entry.data = new_data
    _LOGGER.info(
        "Identifiant de webhook secret généré pour %s ; les boutons de la télécommande seront re-provisionnés",
        entry.entry_id,
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Décharge l'intégration et libère proprement le webhook, les plateformes, la session et le socket TCP."""
    # 1. Désenregistrement immédiat du webhook local pour rejeter tout nouvel appel entrant
    async_unregister_webhook(hass, entry)

    # 2. Déchargement ordonné des plateformes
    unload_ok = True
    if PLATFORMS and hasattr(hass, "config_entries") and hasattr(hass.config_entries, "async_unload_platforms"):
        unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    if not unload_ok:
        return False

    # 3. Récupération et nettoyage des descripteurs de connexion et sessions TCP
    data = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    if not data and hasattr(entry, "runtime_data"):
        data = getattr(entry, "runtime_data", None)

    if data:
        coordinator = getattr(data, "coordinator", data.get("coordinator") if isinstance(data, dict) else None)
        if coordinator is not None and hasattr(coordinator, "async_cancel_pending_resync"):
            cancel_res = coordinator.async_cancel_pending_resync()
            if asyncio.iscoroutine(cancel_res):
                await cancel_res

        sync_task = data.get("_sync_task") if isinstance(data, dict) else getattr(data, "_sync_task", None)
        if sync_task is not None and hasattr(sync_task, "done") and not sync_task.done():
            sync_task.cancel()
            try:
                await sync_task
            except (asyncio.CancelledError, Exception):
                pass

        client = getattr(data, "client", data.get("client") if isinstance(data, dict) else data)
        if client and hasattr(client, "close"):
            await client.close()

        session = getattr(data, "session", data.get("session") if isinstance(data, dict) else None)
        if session and hasattr(session, "close"):
            close_res = session.close()
            if asyncio.iscoroutine(close_res):
                await close_res

    # 4. Réinitialisation explicite de runtime_data
    if hasattr(entry, "runtime_data"):
        entry.runtime_data = None

    # 5. Nettoyage de l'espace de domaine et des services si vide
    if DOMAIN in hass.data and not hass.data[DOMAIN]:
        hass.data.pop(DOMAIN, None)
        if hasattr(hass, "services") and hasattr(hass.services, "async_remove"):
            for svc_name in (
                SERVICE_SET_CAROUSEL_ORDER,
                SERVICE_SET_CUSTOM_UI_LAYOUT,
                SERVICE_RESTORE_CUSTOM_UI_LAYOUT,
            ):
                if hasattr(hass.services, "has_service") and hass.services.has_service(DOMAIN, svc_name):
                    hass.services.async_remove(DOMAIN, svc_name)

    return True


def _resolve_runtime_data(hass: HomeAssistant, entry_id: str | None = None) -> Any:
    """Résout le conteneur SmartRemoteData cible pour un appel de service."""
    domain_data = getattr(hass, "data", {}).get(DOMAIN, {}) if hasattr(hass, "data") else {}
    if not isinstance(domain_data, Mapping) or not domain_data:
        raise HomeAssistantError("Aucune télécommande Smart Remote n'est configurée ou active")

    if isinstance(entry_id, str) and entry_id.strip():
        target = domain_data.get(entry_id.strip())
        if target is None:
            raise HomeAssistantError(f"ConfigEntry Smart Remote introuvable : {entry_id}")
        return target

    return next(iter(domain_data.values()))


def _extract_carousel_from_runtime(runtime_data: Any) -> list[dict[str, Any]]:
    """Extrait la liste carousel_order en cache du coordinateur si disponible."""
    coordinator = getattr(runtime_data, "coordinator", None) or (
        runtime_data.get("coordinator") if isinstance(runtime_data, Mapping) else None
    )
    coord_data = getattr(coordinator, "data", None) if coordinator else None
    if isinstance(coord_data, Mapping):
        raw_settings = coord_data.get("raw_settings")
        if isinstance(raw_settings, Mapping) and isinstance(raw_settings.get("carousel_order"), list):
            return list(raw_settings["carousel_order"])
    return []


def _async_register_services(hass: HomeAssistant) -> None:
    """Enregistre les services Home Assistant du Jalon v0.6 (Carrousel & Custom UI 6x12)."""
    if not hasattr(hass, "services") or not hasattr(hass.services, "async_register"):
        return

    async def handle_set_carousel_order(call: Any) -> None:
        data = getattr(call, "data", None) or getattr(call, "service_data", {}) or {}
        runtime_data = _resolve_runtime_data(hass, data.get("entry_id"))
        client: AsyncSmartRemoteClient = getattr(
            runtime_data, "client", runtime_data.get("client") if isinstance(runtime_data, Mapping) else None
        )
        coordinator = getattr(
            runtime_data, "coordinator", runtime_data.get("coordinator") if isinstance(runtime_data, Mapping) else None
        )
        items = data.get("items") if "items" in data else data.get("carousel_order")
        if items is not None and not isinstance(items, list):
            raise HomeAssistantError("Le paramètre 'items' doit être une liste d'écrans")
        wh_name = data.get(CONF_WEBHOOK_SCREEN_NAME)
        pin_first = bool(data.get(CONF_PIN_HA_FIRST, False))

        try:
            await client.async_update_carousel_order(
                items,
                webhook_screen_name=str(wh_name) if isinstance(wh_name, str) else None,
                pin_ha_first=pin_first,
            )
            if coordinator is not None and hasattr(coordinator, "async_request_refresh"):
                await coordinator.async_request_refresh()
        except Exception as err:
            raise HomeAssistantError(f"Échec de la mise à jour du carrousel Smart Remote : {err}") from err

    async def handle_set_custom_ui_layout(call: Any) -> None:
        data = getattr(call, "data", None) or getattr(call, "service_data", {}) or {}
        runtime_data = _resolve_runtime_data(hass, data.get("entry_id"))
        client: AsyncSmartRemoteClient = getattr(
            runtime_data, "client", runtime_data.get("client") if isinstance(runtime_data, Mapping) else None
        )
        target = str(data.get("device") or data.get("component_id") or "").strip()
        if not target:
            raise HomeAssistantError("Le paramètre 'device' ou 'component_id' est requis")

        try:
            carousel = _extract_carousel_from_runtime(runtime_data)
            if not carousel:
                settings = await client.async_request("GET", "/api/settings")
                if isinstance(settings, Mapping) and isinstance(settings.get("carousel_order"), list):
                    carousel = list(settings["carousel_order"])

            component_id = resolve_component_id_from_carousel(target, carousel)
            raw_layout = data.get("raw_layout")
            existing_ui: dict[str, Any] | None = None
            available_commands: list[dict[str, Any]] = []

            if raw_layout is None:
                try:
                    existing_ui = await client.async_get_custom_ui(component_id)
                except Exception:
                    existing_ui = None
                try:
                    available_commands = await client.async_get_device_commands(component_id)
                except Exception:
                    available_commands = []

            payload = build_custom_ui_payload(
                component_id,
                widgets=data.get("widgets"),
                screens=data.get("screens"),
                raw_layout=raw_layout,
                top_key=data.get("top_key", "power"),
                top_icon=str(data.get("top_icon") or "speakers"),
                existing_ui=existing_ui,
                available_commands=available_commands,
            )
            await client.async_set_custom_ui(component_id, payload)
        except HomeAssistantError:
            raise
        except Exception as err:
            raise HomeAssistantError(
                f"Échec de la configuration Custom UI 6x12 pour {target!r} : {err}"
            ) from err

    async def handle_restore_custom_ui_layout(call: Any) -> None:
        data = getattr(call, "data", None) or getattr(call, "service_data", {}) or {}
        runtime_data = _resolve_runtime_data(hass, data.get("entry_id"))
        client: AsyncSmartRemoteClient = getattr(
            runtime_data, "client", runtime_data.get("client") if isinstance(runtime_data, Mapping) else None
        )
        target = str(data.get("device") or data.get("component_id") or "").strip()
        if not target:
            raise HomeAssistantError("Le paramètre 'device' ou 'component_id' est requis")

        try:
            carousel = _extract_carousel_from_runtime(runtime_data)
            if not carousel:
                settings = await client.async_request("GET", "/api/settings")
                if isinstance(settings, Mapping) and isinstance(settings.get("carousel_order"), list):
                    carousel = list(settings["carousel_order"])

            component_id = resolve_component_id_from_carousel(target, carousel)
            await client.async_restore_custom_ui(component_id)
        except Exception as err:
            raise HomeAssistantError(
                f"Échec de la restauration Custom UI pour {target!r} : {err}"
            ) from err

    for svc_name, handler in (
        (SERVICE_SET_CAROUSEL_ORDER, handle_set_carousel_order),
        (SERVICE_SET_CUSTOM_UI_LAYOUT, handle_set_custom_ui_layout),
        (SERVICE_RESTORE_CUSTOM_UI_LAYOUT, handle_restore_custom_ui_layout),
    ):
        if not (hasattr(hass.services, "has_service") and hass.services.has_service(DOMAIN, svc_name)):
            hass.services.async_register(DOMAIN, svc_name, handler)


async def update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Met à jour les options et recharge la configuration avec re-synchronisation.

    Une mise à jour interne de ``entry.data`` (clôture de la migration du webhook) pose
    ``_skip_reload_if_options`` avec les options du setup : si elles n'ont pas changé depuis, l'écouteur
    ne recharge pas l'intégration. Un vrai changement d'options déclenche toujours le rechargement.
    """
    domain_data = getattr(hass, "data", {}).get(DOMAIN, {}) if hasattr(hass, "data") else {}
    current = domain_data.get(entry.entry_id) if isinstance(domain_data, Mapping) else None
    if isinstance(current, dict):
        expected_options = current.pop("_skip_reload_if_options", None)
        raw_options = getattr(entry, "options", None)
        current_options = dict(raw_options) if isinstance(raw_options, Mapping) else {}
        if expected_options is not None and expected_options == current_options:
            return

    if hasattr(hass, "config_entries") and hasattr(hass.config_entries, "async_reload"):
        await hass.config_entries.async_reload(entry.entry_id)
        return

    # Repli de secours sans reload : déclenchement direct de la synchronisation si disponible
    data_map = getattr(hass, "data", None)
    if isinstance(data_map, dict):
        runtime_data = data_map.get(DOMAIN, {}).get(entry.entry_id)
        if runtime_data:
            injector = getattr(runtime_data, "injector", None) or (
                runtime_data.get("injector") if isinstance(runtime_data, dict) else None
            )
            if injector and hasattr(injector, "async_sync_entities"):
                if hasattr(hass, "async_create_task"):
                    hass.async_create_task(injector.async_sync_entities())
                else:
                    asyncio.create_task(injector.async_sync_entities())
