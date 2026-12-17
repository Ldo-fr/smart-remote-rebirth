"""Module d'injection Server-Driven UI Lua pour Sevenhugs Smart Remote (SR1A).

Traduit les entités Home Assistant (light, switch, scene, media_player) en
déclencheurs de boutons HTTP pour l'assistant Lua embarqué de la télécommande
(/api/devices/sevenhugs.control.webhooks/setup).

Gère la sérialisation des synchronisations, la tolérance aux pannes réseau
et aux cycles de veille du matériel, et l'intégration avec le webhook local.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
import hashlib
import json
import logging
from typing import Any

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .client import (
    AsyncSmartRemoteClient,
    SmartRemoteAuthError,
    SmartRemoteConnectionError,
)
from .const import (
    CONF_CAROUSEL_ORDER,
    CONF_LAST_SYNC_FINGERPRINT,
    CONF_PUSHED_SCREENS,
    CONF_REMOTE_ID,
    CONF_SERIAL_NUMBER,
    CONF_TRIGGER_RESYNC,
)
from .entry_updates import async_clear_one_shot_options, async_update_entry_without_reload
from .runtime import get_runtime_data
from .screens import WEBHOOKS_PREFIX, PushedScreen, Screen, carousel_layout, get_pushed_screens, get_screens
from .webhook import async_finalize_webhook_migration, async_generate_webhook_url

_LOGGER = logging.getLogger(__name__)

# Erreurs réseau et transport tolérées lors des cycles de veille
_NETWORK_ERRORS: tuple[type[Exception], ...] = (
    SmartRemoteConnectionError,
    TimeoutError,
    asyncio.TimeoutError,
    ConnectionError,
    OSError,
    aiohttp.ClientError,
)

# Mappage par défaut des domaines vers l'action de service Home Assistant
DEFAULT_DOMAIN_ACTIONS: dict[str, str] = {
    "light": "toggle",
    "switch": "toggle",
    "scene": "turn_on",
    "script": "turn_on",
    "button": "press",
    "cover": "toggle",
    "fan": "toggle",
    "media_player": "toggle",
    "input_boolean": "toggle",
    "automation": "trigger",
}

__all__ = [
    "DEFAULT_DOMAIN_ACTIONS",
    "SmartRemoteLuaInjector",
]


class SmartRemoteLuaInjector:
    """Gestionnaire de traduction et d'injection des boutons UI vers la télécommande."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: AsyncSmartRemoteClient) -> None:
        """Initialise l'injecteur Lua."""
        self.hass = hass
        self.entry = entry
        self.client = client
        self._lock = asyncio.Lock()
        self._pending_resync: bool = False
        # Un envoi forcé qui a échoué reste forcé lors de sa nouvelle tentative
        self._retry_forced: bool = False

    @property
    def pending_resync(self) -> bool:
        """True si la dernière synchronisation a échoué et doit être retentée au prochain réveil."""
        return self._pending_resync

    @property
    def _entry_title(self) -> str:
        """Retourne le titre ou l'identifiant lisible de l'entrée."""
        return self.entry.title or self.entry.data.get(CONF_SERIAL_NUMBER) or self.entry.entry_id

    @property
    def remote_id(self) -> str:
        """Identifiant de la télécommande envoyé dans le payload (repli : numéro de série)."""
        val = self.entry.data.get(CONF_REMOTE_ID) or self.entry.data.get(CONF_SERIAL_NUMBER)
        return val if isinstance(val, str) else ""

    @property
    def webhook_url(self) -> str:
        """Résout l'URL complète du webhook local Home Assistant."""
        return async_generate_webhook_url(self.hass, self.entry)

    def convert_entity_to_trigger(
        self,
        entity_id: str,
        webhook_url: str | None = None,
    ) -> dict[str, Any] | None:
        """Convertit un identifiant d'entité en spécification de déclencheur HTTP."""
        if not isinstance(entity_id, str):
            _LOGGER.warning("Entité ignorée : attendu str, reçu %r", entity_id)
            return None

        entity_id = entity_id.strip()
        if not entity_id or "." not in entity_id:
            _LOGGER.warning("Identifiant d'entité malformé ignoré : %r", entity_id)
            return None

        domain, _, object_id = entity_id.partition(".")
        domain = domain.strip().lower()
        object_id = object_id.strip()

        if not domain or not object_id or object_id.startswith(".") or object_id.endswith("."):
            _LOGGER.warning("Entité malformée ignorée (domaine ou objet vide) : %r", entity_id)
            return None

        default_action = DEFAULT_DOMAIN_ACTIONS.get(domain)
        if default_action is None:
            _LOGGER.warning(
                "Domaine '%s' non supporté pour l'entité '%s'. Domaines supportés: %s",
                domain,
                entity_id,
                list(DEFAULT_DOMAIN_ACTIONS.keys()),
            )
            return None

        target_url = webhook_url or self.webhook_url
        normalized_entity_id = f"{domain}.{object_id}"

        # Récupération du friendly_name depuis hass.states avec fallback vers entity_id
        friendly_name = normalized_entity_id
        state = self.hass.states.get(entity_id) or self.hass.states.get(normalized_entity_id)
        if state is not None:
            raw_fn = state.attributes.get("friendly_name")
            if isinstance(raw_fn, str) and raw_fn.strip():
                friendly_name = raw_fn.strip()

        payload_dict = {
            "event": "button_press",
            "domain": domain,
            "action": default_action,
            "entity_id": normalized_entity_id,
            "source_remote": self.remote_id,
        }

        return {
            "name": friendly_name,
            "method": "POST",
            "url": target_url,
            "body": json.dumps(payload_dict),
        }

    def async_build_triggers_from_entities(
        self,
        entity_ids: list[str] | Iterable[str] | None,
    ) -> list[dict[str, Any]]:
        """Construit la liste des déclencheurs de boutons à partir des entités fournies.

        Filtre les entités invalides ou doublons, extrait le friendly name et assemble
        le dictionnaire attendu par AsyncSmartRemoteClient.async_push_webhooks.
        """
        if not entity_ids:
            return []

        if not isinstance(entity_ids, (list, tuple, set)) or isinstance(entity_ids, (str, bytes, Mapping)):
            _LOGGER.warning("Type de collection d'entités non supporté : %r", type(entity_ids))
            return []

        webhook_url = self.webhook_url
        triggers: list[dict[str, Any]] = []
        seen_entities: set[str] = set()

        for raw_entity in entity_ids:
            if not isinstance(raw_entity, str):
                continue
            entity_id = raw_entity.strip()
            if not entity_id or "." not in entity_id:
                continue

            normalized_id = entity_id.lower()
            if normalized_id in seen_entities:
                continue

            trigger = self.convert_entity_to_trigger(entity_id, webhook_url=webhook_url)
            if trigger is not None:
                seen_entities.add(normalized_id)
                triggers.append(trigger)

        return triggers

    def _get_existing_webhook_device_ids(self) -> list[str] | None:
        """Appareils Webhooks du carrousel lu par le coordinateur, ou None s'il n'a pas encore été lu."""
        runtime_data = get_runtime_data(self.hass, self.entry.entry_id)
        coord_data = runtime_data.coordinator.data if runtime_data is not None else None
        raw_settings = coord_data.get("raw_settings") if isinstance(coord_data, Mapping) else None
        carousel = raw_settings.get("carousel_order") if isinstance(raw_settings, Mapping) else None
        if not isinstance(carousel, list):
            return None
        return [
            str(item["id"])
            for item in carousel
            if isinstance(item, Mapping) and str(item.get("id", "")).startswith(WEBHOOKS_PREFIX)
        ]

    def _plan(self, force: bool) -> tuple[list[tuple[Screen, list[dict[str, Any]], str, str]], bool]:
        """Écrans à renvoyer (écran, boutons, empreinte, raison) et s'il reste des appareils à supprimer.

        Sans ``force``, un écran n'est renvoyé que si ses boutons ont changé depuis son dernier envoi
        réussi ou si son appareil n'est plus sur la télécommande. Se fonde sur le carrousel lu par le
        coordinateur : aucune requête quand rien n'a changé.
        """
        screens = get_screens(self.entry.options)
        pushed = get_pushed_screens(self.entry.data)
        on_remote = self._get_existing_webhook_device_ids()
        to_push: list[tuple[Screen, list[dict[str, Any]], str, str]] = []
        keep: set[str] = set()
        for screen in screens:
            triggers = self.async_build_triggers_from_entities(screen["entities"])
            if not triggers:
                continue
            fingerprint = self._screen_fingerprint(triggers)
            state = pushed.get(screen["id"])
            if force:
                reason = "envoi demandé"
            elif state is None:
                reason = "aucun envoi réussi enregistré"
            elif on_remote is not None and state["device"] not in on_remote:
                reason = "écran absent de la télécommande"
            elif state["fingerprint"] != fingerprint:
                reason = "boutons modifiés"
            else:
                keep.add(state["device"])
                continue
            to_push.append((screen, triggers, fingerprint, reason))
        # Carrousel pas encore lu : la télécommande doit être interrogée
        stray = on_remote is None or any(device not in keep for device in on_remote)
        return to_push, stray

    async def async_sync_screens(self, *, force: bool = True) -> bool:
        """Envoie les écrans Home Assistant vers la télécommande, puis ordonne et nomme le carrousel.

        Chaque écran est un appareil Webhooks ; renvoyer ses boutons crée un nouvel appareil, puis
        supprime l'ancien. Les appareils Webhooks qui ne correspondent à aucun écran sont supprimés,
        comme un écran sans bouton. Les envois sont sérialisés ; les erreurs de veille ne lèvent pas
        d'exception et laissent une nouvelle tentative au prochain réveil.

        Retourne True si la télécommande est à jour, False si un envoi a échoué.
        """
        async with self._lock:
            force = force or self._retry_forced
            self._retry_forced = force
            to_push, stray = self._plan(force)
            layout = self._layout_fingerprint()
            if not force and not to_push and not stray and layout == self.entry.data.get(CONF_LAST_SYNC_FINGERPRINT):
                _LOGGER.info("Écrans Home Assistant inchangés sur %s : rien à renvoyer", self._entry_title)
                self._pending_resync = False
                self._retry_forced = False
                self._finalize_webhook_migration()
                return True

            pushed = get_pushed_screens(self.entry.data)
            try:
                on_remote = await self.client.async_list_webhook_screens()
                present = set(on_remote)
                for screen, triggers, fingerprint, reason in to_push:
                    _LOGGER.info(
                        "Envoi de l'écran « %s » (%d boutons) vers %s : %s",
                        screen["name"],
                        len(triggers),
                        self._entry_title,
                        reason,
                    )
                    device = await self.client.async_create_webhook_screen(triggers)
                    previous = pushed.get(screen["id"])
                    pushed[screen["id"]] = {"device": device, "fingerprint": fingerprint}
                    present.add(device)
                    self._store_pushed_screens(pushed)
                    if previous is not None and previous["device"] in present:
                        present.discard(previous["device"])
                        await self._async_delete_devices([previous["device"]])

                # Écrans supprimés ou vidés, appareils disparus, et appareils Webhooks d'aucun écran
                screen_ids = {
                    screen["id"]
                    for screen in get_screens(self.entry.options)
                    if self.async_build_triggers_from_entities(screen["entities"])
                }
                pushed = {
                    sid: state for sid, state in pushed.items() if sid in screen_ids and state["device"] in present
                }
                keep = {state["device"] for state in pushed.values()}
                await self._async_delete_devices(sorted(device for device in present if device not in keep))
                self._store_pushed_screens(pushed)

                await self._async_apply_carousel({sid: state["device"] for sid, state in pushed.items()})
                self._store_layout_fingerprint(layout)

            except SmartRemoteAuthError as err:
                _LOGGER.warning(
                    "Échec d'authentification lors de l'envoi des écrans vers %s : %s", self._entry_title, err
                )
                self._pending_resync = True
                return False
            except _NETWORK_ERRORS as err:
                _LOGGER.warning(
                    "Télécommande %s inaccessible ou en veille lors de l'envoi des écrans : %s",
                    self._entry_title,
                    err,
                )
                self._pending_resync = True
                return False
            except asyncio.CancelledError:
                _LOGGER.debug("Envoi des écrans annulé pour %s", self._entry_title)
                raise
            except Exception as err:
                _LOGGER.error(
                    "Erreur inattendue lors de l'envoi des écrans vers %s : %s",
                    self._entry_title,
                    err,
                    exc_info=True,
                )
                self._pending_resync = True
                return False

            _LOGGER.info("Écrans Home Assistant à jour sur %s (%d écrans)", self._entry_title, len(pushed))
            self._pending_resync = False
            self._retry_forced = False
            self._finalize_webhook_migration()
            self._notify_coordinator_wake_up("lua_sync")
            return True

    async def _async_delete_devices(self, devices: list[str]) -> None:
        """Supprime des appareils Webhooks ; un échec est sans gravité (retenté au prochain envoi)."""
        if not devices:
            return
        try:
            await self.client.async_delete_remote_items(devices)
        except _NETWORK_ERRORS as err:
            _LOGGER.debug("Suppression d'anciens écrans Webhooks ignorée : %s", err)

    async def _async_apply_carousel(self, devices: Mapping[str, str]) -> None:
        """Ordonne le carrousel et donne leur nom aux écrans Home Assistant."""
        ordered, names = carousel_layout(self.entry.options, devices)
        await self.client.async_update_carousel_order(list(ordered) if ordered else None, names=names)

    @staticmethod
    def _screen_fingerprint(triggers: list[dict[str, Any]]) -> str:
        """Empreinte des boutons d'un écran (noms, URL et entités)."""
        encoded = json.dumps(triggers, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def _layout_fingerprint(self) -> str:
        """Empreinte de ce qui est appliqué au carrousel après les envois : noms et ordre des écrans."""
        options = self.entry.options
        payload = {
            "screens": [(s["id"], s["name"], s["hidden"]) for s in get_screens(options)],
            "carousel_order": options.get(CONF_CAROUSEL_ORDER),
        }
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def _store_pushed_screens(self, pushed: Mapping[str, PushedScreen]) -> None:
        """Enregistre les appareils Webhooks des écrans, sans recharger l'intégration."""
        if get_pushed_screens(self.entry.data) == dict(pushed) and CONF_PUSHED_SCREENS in self.entry.data:
            return
        self._update_data({CONF_PUSHED_SCREENS: {sid: dict(state) for sid, state in pushed.items()}})

    def _store_layout_fingerprint(self, fingerprint: str) -> None:
        if self.entry.data.get(CONF_LAST_SYNC_FINGERPRINT) != fingerprint:
            self._update_data({CONF_LAST_SYNC_FINGERPRINT: fingerprint})

    def _update_data(self, changes: Mapping[str, Any]) -> None:
        try:
            async_update_entry_without_reload(self.hass, self.entry, data={**self.entry.data, **changes})
        except Exception as err:
            _LOGGER.debug("Mise à jour des données de l'entrée ignorée : %s", err)

    def _finalize_webhook_migration(self) -> None:
        """Après une synchronisation réussie : clôt la migration du webhook et efface la demande de resynchro.

        L'option ``trigger_resync`` est une demande à usage unique : sans remise à zéro, elle relancerait
        une synchronisation complète des boutons à chaque démarrage de Home Assistant.
        """
        try:
            async_finalize_webhook_migration(self.hass, self.entry)
        except Exception as err:
            _LOGGER.debug("Clôture de la migration du webhook ignorée : %s", err)
        try:
            if self.entry.options.get(CONF_TRIGGER_RESYNC) is True:
                async_clear_one_shot_options(self.hass, self.entry, {CONF_TRIGGER_RESYNC: False})
        except Exception as err:
            _LOGGER.debug("Remise à zéro de trigger_resync ignorée : %s", err)

    def _notify_coordinator_wake_up(self, reason: str = "lua_sync") -> None:
        """Notifie le coordinateur d'un réveil confirmé suite à une synchronisation réussie."""
        try:
            runtime_data = get_runtime_data(self.hass, self.entry.entry_id)
            if runtime_data is not None:
                coordinator = runtime_data.coordinator
                self.hass.async_create_task(coordinator.async_handle_wake_up(reason))
        except Exception as err:
            _LOGGER.debug("Notification coordinateur ignorée : %s", err)


