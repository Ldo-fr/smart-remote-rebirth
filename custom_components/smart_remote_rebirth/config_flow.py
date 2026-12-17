"""Flux de configuration Home Assistant pour Sevenhugs Smart Remote."""

from __future__ import annotations

from collections.abc import Mapping
import logging
import re
from typing import Any

import aiohttp
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers import device_registry as dr, selector
from homeassistant.helpers.aiohttp_client import (
    async_create_clientsession,
    async_get_clientsession,
)
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

try:
    import probatio as vol
except ImportError:  # Home Assistant antérieur à probatio, le fork de voluptuous qu'il utilise désormais
    import voluptuous as vol  # type: ignore[no-redef]

from .client import AsyncSmartRemoteClient, SmartRemoteAuthError, SmartRemoteConnectionError
from .const import (
    CONF_API_VERSION,
    CONF_AUTO_SYNC_WEBHOOKS,
    CONF_CAROUSEL_ORDER,
    CONF_CLIENT_PRIVATE_KEY,
    CONF_CLIENT_PUBLIC_KEY,
    CONF_CONTROLLER_ID,
    CONF_DELETE_DEVICES,
    CONF_HOST,
    CONF_MIN_API_VERSION,
    CONF_POLLING_INTERVAL,
    CONF_PORT,
    CONF_REMOTE_ID,
    CONF_REMOTE_PUBLIC_KEY,
    CONF_SCREENS,
    CONF_SERIAL_NUMBER,
    CONF_SESSION_READ_KEY,
    CONF_SESSION_WRITE_KEY,
    CONF_TIMEOUT,
    CONF_TRIGGER_RESYNC,
    CONF_WEBHOOK_ID,
    DEFAULT_AUTO_SYNC_WEBHOOKS,
    DEFAULT_EXPOSED_DOMAINS,
    DEFAULT_POLLING_INTERVAL,
    DEFAULT_PORT,
    DEFAULT_TIMEOUT,
    DEFAULT_TRIGGER_RESYNC,
    DEFAULT_WEBHOOK_SCREEN_NAME,
    DOMAIN,
    ERROR_CANNOT_CONNECT,
    ERROR_INVALID_PIN,
    ERROR_PAIRING_FAILED,
    ERROR_REMOTE_BUSY,
    ERROR_TIMEOUT_CONNECT,
    HA_SCREEN_TOKEN,
    HARDWARE_VERSION,
    MANUFACTURER,
    MAX_POLLING_INTERVAL,
    MIN_POLLING_INTERVAL,
    MODEL_SR1A,
    TIMEOUT_CONNECT_CHECK,
)
from .runtime import get_runtime_data
from .screens import (
    WEBHOOKS_PREFIX,
    Screen,
    get_pushed_screens,
    get_screens,
    new_screen_id,
    screen_token,
)

_LOGGER = logging.getLogger(__name__)

# Champs des options : écran choisi, son nom, sa visibilité, ses boutons, sa suppression ; ordre du carrousel
CONF_SCREEN = "screen"
CONF_SCREEN_NAME = "name"
CONF_SCREEN_HIDDEN = "hidden"
CONF_SCREEN_ENTITIES = "entities"
CONF_SCREEN_DELETE = "delete"
CONF_ORDER = "order"
# Choix « Ajouter un écran » de la liste des écrans Home Assistant
NEW_SCREEN = "new"


def _decode_prop(val: Any) -> str:
    """Décode une propriété Zeroconf bytes ou str."""
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    return str(val) if val is not None else ""


class SmartRemoteConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Gestionnaire du flux de configuration Smart Remote Rebirth."""

    VERSION = 1
    # 2 : écrans Home Assistant multiples (options « screens »), cf. async_migrate_entry
    MINOR_VERSION = 2

    def __init__(self) -> None:
        """Initialise l'état interne du flux."""
        super().__init__()
        self.host: str = ""
        self.port: int = DEFAULT_PORT
        self.serial_number: str = ""
        self.remote_id: str = ""
        self.fw_version: str = ""
        self.mac_address: str = ""
        self.api_version: str = ""
        self.min_api_version: str = ""
        self.salt: bytes = b""
        self.b_bytes: bytes = b""
        self._pair_client: AsyncSmartRemoteClient | None = None
        self._pair_session: aiohttp.ClientSession | None = None
        self._reauth_entry: config_entries.ConfigEntry | None = None

    @callback
    def async_remove(self) -> None:
        """Libère la session d'appairage si le flux est abandonné avant sa fin."""
        if self._pair_client is not None or self._pair_session is not None:
            self.hass.async_create_task(self._async_close_pair_client())

    async def _async_close_pair_client(self) -> None:
        """Ferme le client d'appairage et la session HTTP dédiée créée pour lui."""
        client, session = self._pair_client, self._pair_session
        self._pair_client = None
        self._pair_session = None
        await _async_close_client_and_session(client, session)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Étape manuelle de saisie de l'hôte et du port."""
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = int(user_input.get(CONF_PORT, DEFAULT_PORT))

            try:
                # Vérification de connectivité HTTP/TCP port 80
                if await self._async_probe_host(host, port):
                    self.host = host
                    self.port = port
                    return await self.async_step_pair_init()

                errors["base"] = ERROR_CANNOT_CONNECT
            except Exception as err:
                _LOGGER.exception("Erreur inattendue lors de la saisie utilisateur: %s", err)
                errors["base"] = ERROR_CANNOT_CONNECT

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_HOST): str,
                vol.Optional(CONF_PORT, default=DEFAULT_PORT): int,
            }),
            errors=errors,
        )

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> config_entries.ConfigFlowResult:
        """Étape de découverte automatique via Zeroconf mDNS."""
        props = discovery_info.properties or {}

        sn = _decode_prop(props.get("sn"))
        remote_id = _decode_prop(props.get("id"))
        fw = _decode_prop(props.get("fw"))
        host = discovery_info.host
        port = discovery_info.port or DEFAULT_PORT

        if sn:
            await self.async_set_unique_id(sn)
            # Règle Gold discovery-update-connection : mise à jour dynamique de l'IP
            self._abort_if_unique_id_configured(updates={CONF_HOST: host, CONF_PORT: port})

        self.host = host
        self.port = port
        self.serial_number = sn
        self.remote_id = remote_id
        self.fw_version = fw

        return await self.async_step_zeroconf_confirm()

    async def async_step_zeroconf_confirm(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Dialogue de confirmation pour la télécommande découverte."""
        if user_input is not None:
            return await self.async_step_pair_init()

        return self.async_show_form(
            step_id="zeroconf_confirm",
            data_schema=vol.Schema({}),
            description_placeholders={
                "name": f"Smart Remote ({self.remote_id or 'Sevenhugs'})",
                "host": self.host,
                "sn": self.serial_number or "Inconnu",
            },
        )

    async def async_step_pair_init(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Initialisation de l'appairage non-bloquante avec écran d'attente (~16s)."""
        errors: dict[str, str] = {}

        if user_input is not None:
            target_host = f"{self.host}:{self.port}" if self.port and self.port != 80 else self.host

            session = async_create_clientsession(
                self.hass,
                verify_ssl=False,
                auto_cleanup=False,
            )
            init_keys: dict[str, Any] = {}
            if self.api_version:
                init_keys[CONF_API_VERSION] = self.api_version
            if self.min_api_version:
                init_keys[CONF_MIN_API_VERSION] = self.min_api_version
            client = AsyncSmartRemoteClient(
                host=target_host,
                session=session,
                keys=init_keys,
            )

            try:
                # Requête M1 tolérant les ~16s de calcul du microcontrôleur sans bloquer l'Event Loop
                salt, b_bytes = await client.async_pair_setup_m1()
                await self._async_close_pair_client()  # Appairage relancé : libère le précédent
                self._pair_client = client
                self._pair_session = session
                self.salt = salt
                self.b_bytes = b_bytes
                return await self.async_step_pair_pin()

            except SmartRemoteConnectionError as err:
                err_msg = str(err).lower()
                if "500" in err_msg or "busy" in err_msg:
                    errors["base"] = ERROR_REMOTE_BUSY
                elif "timeout" in err_msg:
                    errors["base"] = ERROR_TIMEOUT_CONNECT
                else:
                    errors["base"] = ERROR_CANNOT_CONNECT
                await _async_close_client_and_session(client, session)

            except TimeoutError:
                errors["base"] = ERROR_TIMEOUT_CONNECT
                await _async_close_client_and_session(client, session)

            except Exception as err:
                _LOGGER.exception("Erreur inattendue lors de pair_setup_m1: %s", err)
                errors["base"] = ERROR_PAIRING_FAILED
                await _async_close_client_and_session(client, session)

        return self.async_show_form(
            step_id="pair_init",
            data_schema=vol.Schema({}),
            errors=errors,
        )

    async def async_step_pair_pin(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Saisie et validation du code PIN, échange cryptographique et création ConfigEntry."""
        errors: dict[str, str] = {}

        if user_input is not None:
            raw_pin = str(user_input.get("pin", ""))
            clean_pin = re.sub(r"[^0-9]", "", raw_pin)

            # Rejet immédiat si format invalide (doit contenir exactement 8 chiffres)
            if len(clean_pin) != 8:
                errors["base"] = ERROR_INVALID_PIN
                return self.async_show_form(
                    step_id="pair_pin",
                    data_schema=vol.Schema({vol.Required("pin", default=raw_pin): str}),
                    errors=errors,
                )

            formatted_pin = f"{clean_pin[:3]}-{clean_pin[3:5]}-{clean_pin[5:]}"

            if not self._pair_client:
                errors["base"] = ERROR_PAIRING_FAILED
                return self.async_show_form(
                    step_id="pair_pin",
                    data_schema=vol.Schema({vol.Required("pin"): str}),
                    errors=errors,
                )

            try:
                # SRP-6a M3-M4 et Ed25519 M5-M6
                remote_id, remote_pk_bytes = await self._pair_client.async_pair_setup_finish(
                    formatted_pin, self.salt, self.b_bytes
                )

                # Pair-Verify M1-M4 immédiat sur la socket Keep-Alive
                await self._pair_client.async_pair_verify()

                # Collecte des métadonnées matérielles réelles
                serial_number = self.serial_number
                mac_address = self.mac_address
                fw_version = self.fw_version
                resolved_id = remote_id or self.remote_id or "5726"

                try:
                    settings = await self._pair_client.async_request("GET", "/api/settings")
                    if isinstance(settings, dict):
                        remotes_list = settings.get("remotes")
                        if isinstance(remotes_list, list) and remotes_list:
                            first_remote = remotes_list[0]
                            serial_number = first_remote.get("serial_number") or serial_number
                            resolved_id = first_remote.get("id") or resolved_id
                            fw_version = first_remote.get("firmware_version") or fw_version
                            mac_address = first_remote.get("mac_address") or mac_address
                        if not serial_number and "serial_number" in settings:
                            serial_number = settings["serial_number"]
                        if not mac_address and "mac_address" in settings:
                            mac_address = settings["mac_address"]
                        if not fw_version and "firmware_version" in settings:
                            fw_version = settings["firmware_version"]
                except Exception as err:
                    _LOGGER.warning("Impossible de récupérer /api/settings: %s", err)

                if serial_number:
                    await self.async_set_unique_id(serial_number, raise_on_progress=False)
                    if not self._reauth_entry:
                        self._abort_if_unique_id_configured()

                keys = getattr(self._pair_client, "keys", getattr(self._pair_client, "_keys", {}))
                entry_data = {
                    CONF_HOST: self.host,
                    CONF_PORT: self.port,
                    CONF_SERIAL_NUMBER: serial_number or "unknown",
                    CONF_CONTROLLER_ID: keys.get(CONF_CONTROLLER_ID, ""),
                    CONF_CLIENT_PRIVATE_KEY: keys.get(CONF_CLIENT_PRIVATE_KEY, ""),
                    CONF_CLIENT_PUBLIC_KEY: keys.get(CONF_CLIENT_PUBLIC_KEY, ""),
                    CONF_REMOTE_ID: resolved_id,
                    CONF_REMOTE_PUBLIC_KEY: keys.get(CONF_REMOTE_PUBLIC_KEY, ""),
                    CONF_SESSION_WRITE_KEY: keys.get(CONF_SESSION_WRITE_KEY, ""),
                    CONF_SESSION_READ_KEY: keys.get(CONF_SESSION_READ_KEY, ""),
                    CONF_API_VERSION: keys.get(CONF_API_VERSION, self._pair_client.api_version),
                    CONF_MIN_API_VERSION: keys.get(CONF_MIN_API_VERSION, self._pair_client.min_api_version),
                }

                # Fermeture du client temporaire de jumelage et de sa session HTTP
                await self._async_close_pair_client()

                # Inscription conditionnelle dans le Device Registry de Home Assistant
                try:
                    entry_id = self._reauth_entry.entry_id if self._reauth_entry else f"7hugs_{serial_number or resolved_id}"
                    device_registry = dr.async_get(self.hass)
                    connections = set()
                    if mac_address:
                        connections.add((dr.CONNECTION_NETWORK_MAC, mac_address))

                    device_registry.async_get_or_create(
                        config_entry_id=entry_id,
                        identifiers={(DOMAIN, serial_number or resolved_id)},
                        connections=connections,
                        manufacturer=MANUFACTURER,
                        model=MODEL_SR1A,
                        name=f"Smart Remote ({resolved_id})",
                        sw_version=fw_version or "0.76.4",
                        hw_version=HARDWARE_VERSION,
                    )
                except Exception as dr_err:
                    _LOGGER.debug("Pré-enregistrement Device Registry ignoré dans le flux (sera finalisé lors du setup): %s", dr_err)

                if self._reauth_entry:
                    return self.async_update_reload_and_abort(
                        self._reauth_entry,
                        data_updates=entry_data,
                        reason="reauth_successful",
                    )

                return self.async_create_entry(
                    title=f"Smart Remote ({resolved_id})",
                    # Nouvelle entrée : aucun bouton n'a encore été poussé vers l'ancienne URL,
                    # l'identifiant secret sera généré au premier setup sans période de transition.
                    data={**entry_data, CONF_WEBHOOK_ID: None},
                    options={
                        CONF_SCREENS: [
                            {"id": new_screen_id(), "name": DEFAULT_WEBHOOK_SCREEN_NAME, "entities": []}
                        ],
                        CONF_POLLING_INTERVAL: DEFAULT_POLLING_INTERVAL,
                        CONF_AUTO_SYNC_WEBHOOKS: DEFAULT_AUTO_SYNC_WEBHOOKS,
                        CONF_TIMEOUT: DEFAULT_TIMEOUT,
                        CONF_TRIGGER_RESYNC: DEFAULT_TRIGGER_RESYNC,
                    },
                )

            except AbortFlow:
                await self._async_close_pair_client()
                raise
            except SmartRemoteAuthError as err:
                _LOGGER.warning("Authentification refusée lors de pair_pin: %s", err)
                errors["base"] = ERROR_INVALID_PIN
            except SmartRemoteConnectionError as err:
                _LOGGER.error("Erreur de connexion lors de pair_pin: %s", err)
                errors["base"] = ERROR_PAIRING_FAILED
            except Exception as err:
                _LOGGER.exception("Erreur inattendue lors de pair_pin: %s", err)
                errors["base"] = ERROR_PAIRING_FAILED

        return self.async_show_form(
            step_id="pair_pin",
            data_schema=vol.Schema({vol.Required("pin"): str}),
            errors=errors,
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Reconfiguration de l'adresse IP / hôte sans ré-appairage cryptographique."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()

        if user_input is not None:
            new_host = user_input[CONF_HOST].strip()
            new_port = int(user_input.get(CONF_PORT, entry.data.get(CONF_PORT, DEFAULT_PORT)))

            # Test de connectivité
            if await self._async_probe_host(new_host, new_port):
                # Vérification que le numéro de série correspond au matériel attendu
                if await self._async_verify_device_match(entry, new_host, new_port):
                    return self.async_update_reload_and_abort(
                        entry,
                        data_updates={CONF_HOST: new_host, CONF_PORT: new_port},
                        reason="reconfigure_successful",
                    )
                errors["base"] = ERROR_CANNOT_CONNECT
            else:
                errors["base"] = ERROR_CANNOT_CONNECT

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema({
                vol.Required(CONF_HOST, default=entry.data.get(CONF_HOST, "")): str,
                vol.Optional(CONF_PORT, default=entry.data.get(CONF_PORT, DEFAULT_PORT)): int,
            }),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> config_entries.ConfigFlowResult:
        """Déclenche la ré-authentification pour renouveler les clés de session."""
        self._reauth_entry = self._get_reauth_entry()
        self.host = self._reauth_entry.data.get(CONF_HOST, "")
        self.port = self._reauth_entry.data.get(CONF_PORT, DEFAULT_PORT)
        self.serial_number = self._reauth_entry.data.get(CONF_SERIAL_NUMBER, "")
        self.remote_id = self._reauth_entry.data.get(CONF_REMOTE_ID, "")
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Confirmation de la réauthentification."""
        if user_input is not None:
            return await self.async_step_pair_init({})

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({}),
            description_placeholders={"host": self.host},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> config_entries.OptionsFlow:
        """Retourne le gestionnaire d'options."""
        return SmartRemoteOptionsFlowHandler()

    async def _async_probe_host(self, host: str, port: int) -> bool:
        """Vérifie la joignabilité d'un hôte sur le port HTTP 80 et détecte X-Version / X-Min-Version."""
        target = f"{host}:{port}" if port != 80 else host
        url = f"http://{target}/api/hello"

        try:
            session = async_get_clientsession(self.hass, verify_ssl=False)
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=TIMEOUT_CONNECT_CHECK)) as resp:
                resp_headers = getattr(resp, "headers", None)
                if resp_headers and hasattr(resp_headers, "get"):
                    r_ver = resp_headers.get("X-Version") or resp_headers.get("x-version")
                    r_min = resp_headers.get("X-Min-Version") or resp_headers.get("x-min-version")
                    if r_ver is not None and str(r_ver).strip().isdigit():
                        self.api_version = str(r_ver).strip()
                    if r_min is not None and str(r_min).strip().isdigit():
                        self.min_api_version = str(r_min).strip()
                # La télécommande retourne 200 sur /api/hello (ou 204/401/403/404 selon la version d'API)
                return resp.status in (200, 204, 401, 403, 404)
        except Exception as err:
            _LOGGER.debug("Échec de la sonde HTTP sur %s: %s", url, err)
            return False

    async def _async_verify_device_match(self, entry: config_entries.ConfigEntry, host: str, port: int) -> bool:
        """Vérifie que le périphérique à la nouvelle adresse correspond au même numéro de série."""
        expected_sn = entry.data.get(CONF_SERIAL_NUMBER)
        if not expected_sn:
            return True

        target = f"{host}:{port}" if port != 80 else host
        session = async_create_clientsession(self.hass, verify_ssl=False, auto_cleanup=False)
        client = AsyncSmartRemoteClient(host=target, session=session, keys=dict(entry.data))

        try:
            await client.async_pair_verify()
            settings = await client.async_request("GET", "/api/settings")
            remotes = settings.get("remotes", [])
            remote_sn = remotes[0].get("serial_number") if remotes else settings.get("serial_number")
            if remote_sn and remote_sn != expected_sn:
                return False
            return True
        except Exception:
            # Si le périphérique a été réinitialisé ou les clés diffèrent, on n'invalide pas par défaut
            return True
        finally:
            await _async_close_client_and_session(client, session)


async def _async_close_client_and_session(
    client: AsyncSmartRemoteClient | None,
    session: aiohttp.ClientSession | None,
) -> None:
    """Ferme un client temporaire du flux de configuration et libère sa session dédiée.

    ``AsyncSmartRemoteClient.close`` ne touche pas à la session. Celles du flux sont créées avec
    ``auto_cleanup=False`` (aucune entrée ne les porte) : Home Assistant ne les libère pas, et
    neutralise leur ``close()``. ``detach()`` les libère sans fermer le connecteur qu'il partage.
    """
    if client is not None:
        await client.close()
    if session is not None:
        session.detach()


class SmartRemoteOptionsFlowHandler(config_entries.OptionsFlow):
    """Gestionnaire d'options avancées pour Smart Remote Rebirth."""

    def __init__(self) -> None:
        """Initialise le gestionnaire d'options ; Home Assistant fournit ``config_entry`` après l'initialisation."""
        super().__init__()
        self._initial_order: list[str] | None = None
        self._selected_screen: str = ""
        self._editing_screen: str | None = None

    def _get_runtime_client_and_carousel(self) -> tuple[AsyncSmartRemoteClient | None, list[dict[str, Any]]]:
        """Récupère le client actif et la liste carousel_order en cache du coordinateur."""
        entry = self._entry
        runtime_data = get_runtime_data(self.hass, entry.entry_id) if entry is not None else None
        if runtime_data is None:
            return None, []
        client = runtime_data.client
        coord_data = runtime_data.coordinator.data
        raw_settings = coord_data.get("raw_settings", {}) if isinstance(coord_data, Mapping) else {}
        carousel = raw_settings.get("carousel_order", []) if isinstance(raw_settings, Mapping) else []
        return client, (list(carousel) if isinstance(carousel, list) else [])

    @property
    def _entry(self) -> config_entries.ConfigEntry | None:
        """La ConfigEntry du flux, ou None si elle a disparu entre-temps."""
        try:
            return self.config_entry
        except (config_entries.UnknownEntry, ValueError):
            return None

    def _get_remote_carousel_options(self, exclude_webhooks: bool = False) -> list[selector.SelectOptionDict]:
        """Extrait la liste des appareils/groupes présents dans le carrousel de la télécommande."""
        entry = self._entry
        runtime_data = get_runtime_data(self.hass, entry.entry_id) if entry is not None else None
        if runtime_data is None:
            return []

        coord_data = runtime_data.coordinator.data
        if not isinstance(coord_data, Mapping):
            return []

        raw_settings = coord_data.get("raw_settings", {})
        if not isinstance(raw_settings, Mapping):
            return []

        carousel = raw_settings.get("carousel_order", [])
        if not isinstance(carousel, list):
            return []

        select_options: list[selector.SelectOptionDict] = []
        for item in carousel:
            if not isinstance(item, Mapping) or not item.get("id"):
                continue
            item_id = str(item["id"])
            if exclude_webhooks and item_id.startswith("sevenhugs.control.webhooks:"):
                continue
            name = str(item.get("name") or item_id)
            category = str(item.get("category") or "device")
            select_options.append({
                "value": item_id,
                "label": f"📟 {name} ({category})",
            })
        return select_options

    def _options(self) -> dict[str, Any]:
        entry = self._entry
        return dict(entry.options) if entry is not None else {}

    def _save(self, options: dict[str, Any]) -> config_entries.ConfigFlowResult:
        """Enregistre les options ; l'intégration se recharge et n'envoie que ce qui a changé."""
        return self.async_create_entry(title="", data=options)

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Menu d'accueil des options."""
        return self.async_show_menu(step_id="init", menu_options=["ha_screens", "carousel", "screen", "advanced"])

    async def async_step_ha_screens(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Liste des écrans Home Assistant, et ajout d'un écran."""
        if user_input is not None:
            choice = str(user_input[CONF_SCREEN])
            self._editing_screen = None if choice == NEW_SCREEN else choice
            return await self.async_step_ha_screen_edit()

        choices = [
            selector.SelectOptionDict(value=screen["id"], label=f"🏠 {screen['name']} ({len(screen['entities'])})")
            for screen in get_screens(self._options())
        ]
        # Libellé traduit par translation_key ; celui-ci ne sert que si la traduction manque
        add_label = "➕ Ajouter un écran" if self.hass.config.language.startswith("fr") else "➕ Add a screen"
        choices.append(selector.SelectOptionDict(value=NEW_SCREEN, label=add_label))
        return self.async_show_form(
            step_id="ha_screens",
            data_schema=vol.Schema({
                vol.Required(CONF_SCREEN): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=choices,
                        mode=selector.SelectSelectorMode.LIST,
                        translation_key="ha_screen",
                    )
                ),
            }),
        )

    async def async_step_ha_screen_edit(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Nom et boutons d'un écran Home Assistant, ou suppression de l'écran."""
        options = self._options()
        screens = get_screens(options)
        current = next((s for s in screens if s["id"] == self._editing_screen), None)
        raw_order = options.get(CONF_CAROUSEL_ORDER)
        errors: dict[str, str] = {}

        if user_input is not None:
            name = str(user_input.get(CONF_SCREEN_NAME) or "").strip()
            entities = [str(e) for e in user_input.get(CONF_SCREEN_ENTITIES) or [] if isinstance(e, str)]
            if current is not None and user_input.get(CONF_SCREEN_DELETE):
                options[CONF_SCREENS] = [s for s in screens if s["id"] != current["id"]]
                if isinstance(raw_order, list):
                    options[CONF_CAROUSEL_ORDER] = [x for x in raw_order if x != screen_token(current["id"])]
                return self._save(options)
            if not name:
                errors[CONF_SCREEN_NAME] = "screen_name_required"
            elif any(
                s["name"].lower() == name.lower() and (current is None or s["id"] != current["id"]) for s in screens
            ):
                errors[CONF_SCREEN_NAME] = "screen_name_exists"
            elif current is None:
                screen: Screen = {"id": new_screen_id(), "name": name, "entities": entities}
                options[CONF_SCREENS] = [*screens, screen]
                if isinstance(raw_order, list):
                    options[CONF_CAROUSEL_ORDER] = [*raw_order, screen_token(screen["id"])]
                return self._save(options)
            else:
                options[CONF_SCREENS] = [
                    {"id": s["id"], "name": name, "entities": entities} if s["id"] == current["id"] else s
                    for s in screens
                ]
                return self._save(options)

        if user_input is not None:
            default_name, default_entities = user_input.get(CONF_SCREEN_NAME, ""), user_input.get(CONF_SCREEN_ENTITIES, [])
        elif current is not None:
            default_name, default_entities = current["name"], current["entities"]
        else:
            default_name, default_entities = "", []
        fields: dict[Any, Any] = {
            vol.Required(CONF_SCREEN_NAME, default=default_name): str,
            vol.Optional(CONF_SCREEN_ENTITIES, default=default_entities): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=list(DEFAULT_EXPOSED_DOMAINS), multiple=True, reorder=True)
            ),
        }
        if current is not None:
            fields[vol.Optional(CONF_SCREEN_DELETE, default=False)] = bool
        return self.async_show_form(step_id="ha_screen_edit", data_schema=vol.Schema(fields), errors=errors)

    async def async_step_carousel(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Ordre des écrans du carrousel, et suppression d'appareils de la télécommande."""
        options = self._options()
        screens = get_screens(options)
        ha_tokens = [screen_token(s["id"]) for s in screens]

        if user_input is not None:
            submitted = [str(x) for x in user_input.get(CONF_ORDER) or [] if x]
            initial = self._initial_order or []
            removed = [x for x in initial if not x.startswith(HA_SCREEN_TOKEN) and x not in submitted]
            # Un écran Home Assistant se supprime depuis sa propre page : retiré de la liste, il reste à la fin
            order = [x for x in submitted if not x.startswith(HA_SCREEN_TOKEN) or x in ha_tokens]
            order += [x for x in ha_tokens if x not in order]
            options[CONF_CAROUSEL_ORDER] = order
            if removed:
                previous = [x for x in options.get(CONF_DELETE_DEVICES) or [] if isinstance(x, str)]
                options[CONF_DELETE_DEVICES] = list(dict.fromkeys(previous + removed))
            return self._save(options)

        entry = self._entry
        pushed = get_pushed_screens(entry.data) if entry is not None else {}
        by_device = {state["device"]: screen_token(sid) for sid, state in pushed.items()}
        labels = {screen_token(s["id"]): f"🏠 {s['name']}" for s in screens}
        _client, carousel = self._get_runtime_client_and_carousel()
        current: list[str] = []
        for item in carousel:
            if not isinstance(item, Mapping) or not item.get("id"):
                continue
            item_id = str(item["id"])
            if item_id.startswith(WEBHOOKS_PREFIX):
                token = by_device.get(item_id)
                if token in labels:
                    current.append(token)
                continue
            current.append(item_id)
            labels[item_id] = f"📟 {item.get('name') or item_id}"
        if not carousel:
            raw_order = options.get(CONF_CAROUSEL_ORDER)
            for token in raw_order if isinstance(raw_order, list) else []:
                if isinstance(token, str) and token not in current and (token in labels or "." in token):
                    current.append(token)
                    labels.setdefault(token, f"📟 {token}")
        current += [x for x in ha_tokens if x not in current]
        self._initial_order = list(current)

        return self.async_show_form(
            step_id="carousel",
            data_schema=vol.Schema({
                vol.Optional(CONF_ORDER, default=current): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[selector.SelectOptionDict(value=x, label=labels[x]) for x in current],
                        multiple=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
            }),
        )

    async def async_step_advanced(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Réglages de communication ; enregistrer renvoie aussi tous les écrans Home Assistant."""
        options = self._options()
        if user_input is not None:
            return self._save({**options, **user_input, CONF_TRIGGER_RESYNC: True})

        raw_polling = options.get(CONF_POLLING_INTERVAL, DEFAULT_POLLING_INTERVAL)
        default_polling = (
            raw_polling
            if isinstance(raw_polling, int) and MIN_POLLING_INTERVAL <= raw_polling <= MAX_POLLING_INTERVAL
            else DEFAULT_POLLING_INTERVAL
        )
        raw_timeout = options.get(CONF_TIMEOUT, DEFAULT_TIMEOUT)
        default_timeout = raw_timeout if isinstance(raw_timeout, int) and 1 <= raw_timeout <= 60 else DEFAULT_TIMEOUT
        return self.async_show_form(
            step_id="advanced",
            data_schema=vol.Schema({
                vol.Optional(CONF_POLLING_INTERVAL, default=default_polling): vol.All(
                    vol.Coerce(int), vol.Range(min=MIN_POLLING_INTERVAL, max=MAX_POLLING_INTERVAL)
                ),
                vol.Optional(CONF_TIMEOUT, default=default_timeout): vol.All(vol.Coerce(int), vol.Range(min=1, max=60)),
            }),
        )

    async def async_step_screen(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Choix de l'écran à renommer ou masquer (l'écran Home Assistant se règle dans le carrousel)."""
        screens = self._get_remote_carousel_options(exclude_webhooks=True)
        if not screens:
            return self.async_abort(reason="no_screens")

        if user_input is not None:
            self._selected_screen = str(user_input[CONF_SCREEN])
            return await self.async_step_screen_edit()

        return self.async_show_form(
            step_id="screen",
            data_schema=vol.Schema({
                vol.Required(CONF_SCREEN): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=screens, mode=selector.SelectSelectorMode.DROPDOWN)
                ),
            }),
        )

    async def async_step_screen_edit(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Nom et visibilité de l'écran choisi dans le carrousel de la télécommande."""
        screen_id = self._selected_screen
        client, carousel = self._get_runtime_client_and_carousel()
        current = next(
            (item for item in carousel if isinstance(item, Mapping) and str(item.get("id")) == screen_id),
            {},
        )
        current_name = str(current.get("name") or screen_id)
        current_hidden = bool(current.get("hidden", False))
        errors: dict[str, str] = {}

        if user_input is not None:
            name = str(user_input.get(CONF_SCREEN_NAME) or "").strip() or current_name
            hidden = bool(user_input.get(CONF_SCREEN_HIDDEN, False))
            if (name, hidden) != (current_name, current_hidden):
                try:
                    if client is None:
                        raise SmartRemoteConnectionError("Télécommande non chargée")
                    await client.async_update_carousel_order([{"id": screen_id, "name": name, "hidden": hidden}])
                except Exception as err:
                    _LOGGER.warning("Écran %s non modifié : %s", screen_id, err)
                    errors["base"] = ERROR_CANNOT_CONNECT
                else:
                    entry = self._entry
                    runtime_data = get_runtime_data(self.hass, entry.entry_id) if entry is not None else None
                    if runtime_data is not None:
                        await runtime_data.coordinator.async_request_refresh()

            if not errors:
                entry = self._entry
                return self.async_create_entry(title="", data=dict(entry.options) if entry is not None else {})

        return self.async_show_form(
            step_id="screen_edit",
            data_schema=vol.Schema({
                vol.Required(CONF_SCREEN_NAME, default=current_name): str,
                vol.Optional(CONF_SCREEN_HIDDEN, default=current_hidden): bool,
            }),
            errors=errors,
            description_placeholders={"screen_name": current_name},
        )
