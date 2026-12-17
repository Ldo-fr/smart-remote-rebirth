"""Composant Home Assistant Sevenhugs Smart Remote (SR1A).

Phase 4 : Initialisation, cycle de vie, coordinateur de données,
gestion des webhooks locaux, injecteur Server-Driven UI Lua et
forwarding multi-plateformes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import contextlib
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.start import async_at_started

from .backup import async_remove_backup
from .client import (
    AsyncSmartRemoteClient,
    SmartRemoteAuthError,
    SmartRemoteConnectionError,
    SmartRemoteError,
)
from .const import (
    CONF_AUTO_SYNC_WEBHOOKS,
    CONF_CAROUSEL_ORDER,
    CONF_DELETE_DEVICES,
    CONF_ENTITIES,
    CONF_HOST,
    CONF_LAST_SYNC_FINGERPRINT,
    CONF_LEGACY_WEBHOOK_PENDING,
    CONF_PORT,
    CONF_TRIGGER_RESYNC,
    CONF_WEBHOOK_ID,
    DEFAULT_AUTO_SYNC_WEBHOOKS,
    DEFAULT_PORT,
    DOMAIN,
    WEBHOOK_ID_PREFIX,
)
from .coordinator import (
    SmartRemoteDataUpdateCoordinator,
)
from .entry_updates import REMOVE, async_clear_one_shot_options, should_skip_reload
from .lua_injector import SmartRemoteLuaInjector
from .runtime import SmartRemoteConfigEntry, SmartRemoteData, get_runtime_data
from .screens import carousel_layout, get_pushed_screens, migrate_legacy_options
from .services import async_setup_services
from .webhook import (
    async_build_secret_webhook_id,
    async_register_webhook,
    async_unregister_webhook,
)

_LOGGER = logging.getLogger(__name__)

# Configuration uniquement via l'interface (ConfigEntry) : pas de configuration YAML
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# Plateformes de l'intégration (FR-3 : binary_sensor et button uniquement)
PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.BUTTON]

__all__ = [
    "DOMAIN",
    "PLATFORMS",
    "AsyncSmartRemoteClient",
    "SmartRemoteAuthError",
    "SmartRemoteConnectionError",
    "SmartRemoteDataUpdateCoordinator",
    "SmartRemoteError",
    "SmartRemoteLuaInjector",
    "SmartRemoteData",
    "async_migrate_entry",
    "async_setup",
    "async_setup_entry",
    "async_unload_entry",
    "update_listener",
]


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Initialise le composant Smart Remote Rebirth (mode déclaratif YAML non supporté, UI uniquement).

    Les services sont enregistrés ici, une seule fois, et non à chaque ConfigEntry.
    """
    async_setup_services(hass)
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Convertit les entrées d'avant la 0.13 : leur unique écran Home Assistant devient une liste d'écrans.

    Le premier envoi qui suit recrée l'écran et supprime l'ancien appareil Webhooks.
    """
    if entry.version > 1:
        return False
    if entry.minor_version < 2:
        options = migrate_legacy_options(entry.options, entry.data)
        data = {k: v for k, v in entry.data.items() if k not in (CONF_ENTITIES, CONF_LAST_SYNC_FINGERPRINT)}
        hass.config_entries.async_update_entry(entry, data=data, options=options, minor_version=2)
        _LOGGER.info("Écran Home Assistant de %s converti en liste d'écrans", entry.title)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SmartRemoteConfigEntry) -> bool:
    """Initialise l'intégration Smart Remote Rebirth à partir d'une ConfigEntry."""
    host = entry.data[CONF_HOST]
    port = entry.data.get(CONF_PORT, DEFAULT_PORT)
    target_host = f"{host}:{port}" if port and port != 80 else host

    # ClientSession dédiée : Home Assistant la détache lui-même au déchargement de l'entrée
    # et à son arrêt (auto_cleanup), sans fermer le connecteur qu'il partage entre sessions.
    session = async_create_clientsession(hass, verify_ssl=False)

    client = AsyncSmartRemoteClient(
        host=target_host,
        session=session,
        keys=dict(entry.data),
    )

    # Coordinateur de données (Requirement R1 & R4)
    coordinator = SmartRemoteDataUpdateCoordinator(hass, client, entry)

    # Injecteur Server-Driven UI Lua (Phase 4 / Requirement R2)
    injector = SmartRemoteLuaInjector(hass, entry, client)

    # Rangé avant le premier rafraîchissement : async_unload_entry libère ainsi les ressources
    # si la suite du setup échoue
    runtime_data = SmartRemoteData(
        client=client,
        session=session,
        coordinator=coordinator,
        injector=injector,
    )
    # Pas de garde hasattr() : ConfigEntry déclare runtime_data sans valeur, l'attribut
    # n'existe qu'une fois affecté (hasattr() le voyait donc absent dans le vrai Home Assistant).
    entry.runtime_data = runtime_data

    # Premier rafraîchissement d'état initial, webhook, écouteur d'options, aiguillage des plateformes et sync
    try:
        # Migration : attribue un identifiant de webhook secret (non devinable) aux entrées qui n'en ont pas.
        # Les boutons déjà poussés sur la télécommande pointent vers l'ancienne URL : ils sont
        # re-provisionnés par une synchronisation forcée plus bas, même si auto_sync_webhooks est désactivé,
        # et à chaque démarrage tant que la transition n'est pas close (télécommande en veille).
        webhook_id_migrated = _async_ensure_secret_webhook_id(hass, entry)
        legacy_webhook_pending = entry.data.get(CONF_LEGACY_WEBHOOK_PENDING) is True

        # Enregistrement du webhook local sécurisé (Phase 4 / Requirement R1)
        webhook_id = async_register_webhook(hass, entry)
        runtime_data.webhook_id = webhook_id

        await coordinator.async_config_entry_first_refresh()

        # Écouteur de rechargement lors de la modification des options
        runtime_data.options_at_setup = dict(entry.options)
        entry.async_on_unload(entry.add_update_listener(update_listener))

        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

        # Synchronisation en arrière-plan non-bloquante des entités vers la télécommande (Phase 4 / R2, R3, R4)
        options = dict(entry.options)
        delete_devices = options.get(CONF_DELETE_DEVICES)
        if isinstance(delete_devices, (list, tuple, set)) and delete_devices:
            coord_data = coordinator.data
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

            deletes_done = not pending_deletes
            if pending_deletes:
                try:
                    _LOGGER.info(
                        "Suppression de %d appareil(s)/groupe(s) sur la télécommande : %s",
                        len(pending_deletes),
                        pending_deletes,
                    )
                    await client.async_delete_remote_items(pending_deletes)
                    deletes_done = True
                    await coordinator.async_request_refresh()
                except Exception as del_err:
                    # La demande reste enregistrée : nouvelle tentative au prochain démarrage
                    _LOGGER.warning("Erreur lors de la suppression d'appareils sur la télécommande: %s", del_err)

            # Demande à usage unique : effacée une fois les appareils supprimés (ou déjà absents),
            # pour ne pas être rejouée à chaque démarrage ou rechargement
            if deletes_done:
                async_clear_one_shot_options(hass, entry, {CONF_DELETE_DEVICES: REMOVE})

        auto_sync = options.get(CONF_AUTO_SYNC_WEBHOOKS, DEFAULT_AUTO_SYNC_WEBHOOKS)
        trigger_resync = options.get(CONF_TRIGGER_RESYNC, False) or webhook_id_migrated or legacy_webhook_pending
        carousel_order_opt = options.get(CONF_CAROUSEL_ORDER)
        if isinstance(carousel_order_opt, list) and carousel_order_opt and not (trigger_resync or auto_sync):
            try:
                devices = {sid: state["device"] for sid, state in get_pushed_screens(entry.data).items()}
                ordered, names = carousel_layout(options, devices)
                await client.async_update_carousel_order(list(ordered) if ordered else None, names=names)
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
            force = bool(trigger_resync)

            # Le nom des boutons vient de l'état des entités : au démarrage de Home Assistant, celles des
            # autres intégrations ne sont pas encore chargées (nom remplacé par l'entity_id, empreinte
            # différente d'un démarrage à l'autre). L'envoi attend donc la fin du démarrage.
            @callback
            def _async_start_sync(_hass: HomeAssistant) -> None:
                runtime_data.sync_task = hass.async_create_task(injector.async_sync_screens(force=force))

            entry.async_on_unload(async_at_started(hass, _async_start_sync))

    except Exception:
        await async_unload_entry(hass, entry)
        raise

    return True


def _async_ensure_secret_webhook_id(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Génère et persiste un identifiant de webhook secret si la ConfigEntry n'en possède pas.

    Retourne True si un nouvel identifiant a été attribué (les boutons de la télécommande
    doivent alors être re-provisionnés avec la nouvelle URL).
    """
    data = entry.data
    current = data.get(CONF_WEBHOOK_ID)
    if isinstance(current, str) and current.startswith(WEBHOOK_ID_PREFIX):
        return False

    new_data = {**data, CONF_WEBHOOK_ID: async_build_secret_webhook_id(entry.entry_id)}
    # Clé absente = entrée créée par une version antérieure : des boutons pointent peut-être déjà vers
    # l'ancienne URL, qui reste servie jusqu'au re-provisionnement. Clé à None = nouvel appairage.
    if CONF_WEBHOOK_ID not in data:
        new_data[CONF_LEGACY_WEBHOOK_PENDING] = True
    hass.config_entries.async_update_entry(entry, data=new_data)
    _LOGGER.info(
        "Identifiant de webhook secret généré pour %s ; les boutons de la télécommande seront re-provisionnés",
        entry.entry_id,
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SmartRemoteConfigEntry) -> bool:
    """Décharge l'intégration et libère proprement le webhook, les plateformes, la session et le socket TCP."""
    # 1. Désenregistrement immédiat du webhook local pour rejeter tout nouvel appel entrant
    async_unregister_webhook(hass, entry)

    # 2. Déchargement ordonné des plateformes
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False

    # 3. Arrêt des tâches en cours, fermeture du client et libération de la session HTTP
    data = get_runtime_data(hass, entry.entry_id)
    if data is not None:
        await data.coordinator.async_cancel_pending_resync()

        if data.sync_task is not None and not data.sync_task.done():
            data.sync_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await data.sync_task

        await data.client.close()

        # Une session créée par Home Assistant ne se ferme pas (close() est neutralisé et signalé
        # comme un mauvais usage) : on la détache de son connecteur partagé.
        data.session.detach()

    # 4. Retrait de runtime_data, comme le fait Home Assistant après un déchargement (utile aussi
    # quand async_setup_entry échoue et décharge l'entrée lui-même)
    if hasattr(entry, "runtime_data"):
        object.__delattr__(entry, "runtime_data")

    return True


async def update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Met à jour les options et recharge la configuration avec re-synchronisation.

    Les mises à jour internes de la ConfigEntry (cf. ``entry_updates``) ne rechargent pas l'intégration
    tant que les options sont celles attendues ; un vrai changement d'options recharge toujours.
    """
    if should_skip_reload(hass, entry):
        return

    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Supprime la sauvegarde de configuration avec l'intégration (elle contient la clé de la télécommande)."""
    await async_remove_backup(hass, entry.entry_id)
