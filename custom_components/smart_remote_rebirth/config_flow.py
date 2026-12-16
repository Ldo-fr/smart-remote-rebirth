"""Flux de configuration Home Assistant pour Sevenhugs Smart Remote."""

from __future__ import annotations

from collections.abc import Mapping
import logging
import re
from typing import Any

import aiohttp
from homeassistant import config_entries
import voluptuous as vol

try:
    from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
except (ImportError, ModuleNotFoundError):
    from homeassistant.components.zeroconf import ZeroconfServiceInfo

from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow, FlowResult

try:
    from homeassistant.data_entry_flow import section as ha_section
except ImportError:
    ha_section = None  # type: ignore[assignment]

from homeassistant.helpers import device_registry as dr, selector
from homeassistant.helpers.aiohttp_client import (
    async_create_clientsession,
    async_get_clientsession,
)

from .client import AsyncSmartRemoteClient, SevenhugsAuthError, SevenhugsConnectionError
from .const import (
    CONF_API_VERSION,
    CONF_AUTO_SYNC_WEBHOOKS,
    CONF_CAROUSEL_ORDER,
    CONF_CLIENT_PRIVATE_KEY,
    CONF_CLIENT_PUBLIC_KEY,
    CONF_CONTROLLER_ID,
    CONF_CUSTOMIZE_DEVICE,
    CONF_DELETE_DEVICES,
    CONF_ENTITIES,
    CONF_HOST,
    CONF_MIN_API_VERSION,
    CONF_PIN_HA_FIRST,
    CONF_POLLING_INTERVAL,
    CONF_PORT,
    CONF_REMOTE_ID,
    CONF_REMOTE_PUBLIC_KEY,
    CONF_SERIAL_NUMBER,
    CONF_SESSION_READ_KEY,
    CONF_SESSION_WRITE_KEY,
    CONF_TIMEOUT,
    CONF_TRIGGER_RESYNC,
    CONF_WEBHOOK_ID,
    CONF_WEBHOOK_SCREEN_NAME,
    DEFAULT_AUTO_SYNC_WEBHOOKS,
    DEFAULT_ENTITIES,
    DEFAULT_EXPOSED_DOMAINS,
    DEFAULT_PIN_HA_FIRST,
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
    HARDWARE_VERSION,
    MANUFACTURER,
    MAX_POLLING_INTERVAL,
    MIN_POLLING_INTERVAL,
    MODEL_SR1A,
    TIMEOUT_CONNECT_CHECK,
)
from .custom_ui import build_custom_ui_payload

_LOGGER = logging.getLogger(__name__)


def _decode_prop(val: Any) -> str:
    """Décode une propriété Zeroconf bytes ou str."""
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    return str(val) if val is not None else ""


class SmartRemoteConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Gestionnaire du flux de configuration Smart Remote Rebirth."""

    VERSION = 1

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

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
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

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> FlowResult:
        """Étape de découverte automatique via Zeroconf mDNS."""
        props = discovery_info.properties or {}

        sn = _decode_prop(props.get("sn") or props.get(b"sn"))
        remote_id = _decode_prop(props.get("id") or props.get(b"id"))
        fw = _decode_prop(props.get("fw") or props.get(b"fw"))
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

    async def async_step_zeroconf_confirm(self, user_input: dict[str, Any] | None = None) -> FlowResult:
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

    async def async_step_pair_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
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

            except SevenhugsConnectionError as err:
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

    async def async_step_pair_pin(self, user_input: dict[str, Any] | None = None) -> FlowResult:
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
                        CONF_ENTITIES: list(DEFAULT_ENTITIES),
                        CONF_POLLING_INTERVAL: DEFAULT_POLLING_INTERVAL,
                        CONF_AUTO_SYNC_WEBHOOKS: DEFAULT_AUTO_SYNC_WEBHOOKS,
                        CONF_TIMEOUT: DEFAULT_TIMEOUT,
                        CONF_TRIGGER_RESYNC: DEFAULT_TRIGGER_RESYNC,
                    },
                )

            except AbortFlow:
                await self._async_close_pair_client()
                raise
            except SevenhugsAuthError as err:
                _LOGGER.warning("Authentification refusée lors de pair_pin: %s", err)
                errors["base"] = ERROR_INVALID_PIN
            except SevenhugsConnectionError as err:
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

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> FlowResult:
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

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> FlowResult:
        """Déclenche la ré-authentification pour renouveler les clés de session."""
        self._reauth_entry = self._get_reauth_entry()
        self.host = self._reauth_entry.data.get(CONF_HOST, "")
        self.port = self._reauth_entry.data.get(CONF_PORT, DEFAULT_PORT)
        self.serial_number = self._reauth_entry.data.get(CONF_SERIAL_NUMBER, "")
        self.remote_id = self._reauth_entry.data.get(CONF_REMOTE_ID, "")
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> FlowResult:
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
        return SmartRemoteOptionsFlowHandler(config_entry)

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

    def __init__(self, config_entry: config_entries.ConfigEntry | None = None) -> None:
        """Initialise le gestionnaire d'options (compatible HA 2024.11+ / 2025+)."""
        super().__init__()
        self._config_entry_ref = config_entry
        self._initial_remote_ids: list[str] | None = None
        self._pending_options: dict[str, Any] = {}
        self._selected_custom_device: str = ""
        self._menu_device_map: dict[int, str] = {}
        try:
            self.config_entry = config_entry  # type: ignore[misc]
        except Exception:
            pass

    def __getattr__(self, name: str) -> Any:
        """Résout dynamiquement les étapes 1-clic async_step_custom_device_<idx> du menu principal."""
        if name.startswith("async_step_custom_device_"):
            idx_str = name[len("async_step_custom_device_") :]
            if idx_str.isdigit():
                idx = int(idx_str)

                async def _step_device(user_input: dict[str, Any] | None = None) -> FlowResult:
                    return await self._async_open_custom_device_by_index(idx, user_input)

                return _step_device
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    async def _async_open_custom_device_by_index(
        self, idx: int, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Ouvre directement l'éditeur graphique 6x12 pour l'appareil sélectionné en 1 clic dans le menu."""
        if idx not in self._menu_device_map:
            customizable = [
                opt
                for opt in self._get_remote_carousel_options(exclude_webhooks=True)
                if not opt["value"].startswith("sevenhugs.control.webhooks:")
            ]
            for i, opt in enumerate(customizable):
                self._menu_device_map[i] = opt["value"]

        comp_id = self._menu_device_map.get(idx, "")
        self._selected_custom_device = comp_id
        entry = self._entry
        raw_opts = getattr(entry, "options", None) if entry is not None else None
        self._pending_options = dict(raw_opts) if isinstance(raw_opts, Mapping) else {}
        return await self.async_step_custom_ui(user_input)

    def _get_runtime_client_and_carousel(self) -> tuple[AsyncSmartRemoteClient | None, list[dict[str, Any]]]:
        """Récupère le client actif et la liste carousel_order en cache du coordinateur."""
        hass = getattr(self, "hass", None)
        entry = self._entry
        if not hass or not entry or not hasattr(hass, "data") or not isinstance(hass.data, Mapping):
            return None, []
        domain_data = hass.data.get(DOMAIN, {})
        runtime_data = domain_data.get(entry.entry_id) if isinstance(domain_data, Mapping) else None
        if not runtime_data:
            return None, []
        client = getattr(runtime_data, "client", None) or (
            runtime_data.get("client") if isinstance(runtime_data, Mapping) else None
        )
        coordinator = getattr(runtime_data, "coordinator", None) or (
            runtime_data.get("coordinator") if isinstance(runtime_data, Mapping) else None
        )
        coord_data = getattr(coordinator, "data", None) if coordinator else None
        raw_settings = coord_data.get("raw_settings", {}) if isinstance(coord_data, Mapping) else {}
        carousel = raw_settings.get("carousel_order", []) if isinstance(raw_settings, Mapping) else []
        return client, (list(carousel) if isinstance(carousel, list) else [])

    @property
    def _entry(self) -> Any:
        """Retourne la ConfigEntry associée de manière compatible toutes versions HA."""
        if self._config_entry_ref is not None:
            return self._config_entry_ref
        try:
            return self.config_entry
        except Exception:
            return None

    def _get_remote_carousel_options(self, exclude_webhooks: bool = False) -> list[dict[str, str]]:
        """Extrait la liste des appareils/groupes présents dans le carrousel de la télécommande."""
        hass = getattr(self, "hass", None)
        entry = self._entry
        if not hass or not entry or not hasattr(hass, "data") or not isinstance(hass.data, Mapping):
            return []

        domain_data = hass.data.get(DOMAIN, {})
        runtime_data = domain_data.get(entry.entry_id) if isinstance(domain_data, Mapping) else None
        if not runtime_data:
            return []

        coordinator = getattr(runtime_data, "coordinator", None) or (
            runtime_data.get("coordinator") if isinstance(runtime_data, Mapping) else None
        )
        coord_data = getattr(coordinator, "data", None) if coordinator else None
        if not isinstance(coord_data, Mapping):
            return []

        raw_settings = coord_data.get("raw_settings", {})
        if not isinstance(raw_settings, Mapping):
            return []

        carousel = raw_settings.get("carousel_order", [])
        if not isinstance(carousel, list):
            return []

        select_options: list[dict[str, str]] = []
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

    def _get_ha_entity_options(self, selected_entities: list[str]) -> list[dict[str, str]]:
        """Construit les options de sélection pour toutes les entités Home Assistant éligibles."""
        hass = getattr(self, "hass", None)
        allowed_domains = set(DEFAULT_EXPOSED_DOMAINS)
        entity_map: dict[str, str] = {}

        if hass is not None and hasattr(hass, "states"):
            states_obj = hass.states
            all_states: list[Any] = []
            try:
                if hasattr(states_obj, "async_all"):
                    res = states_obj.async_all()
                    if isinstance(res, list):
                        all_states = res
                elif hasattr(states_obj, "_states") and isinstance(states_obj._states, Mapping):
                    all_states = list(states_obj._states.values())
            except Exception:
                all_states = []

            for state in all_states:
                ent_id = getattr(state, "entity_id", None)
                if not isinstance(ent_id, str) or "." not in ent_id:
                    continue
                domain = ent_id.partition(".")[0].lower()
                if domain not in allowed_domains:
                    continue
                attrs = getattr(state, "attributes", None)
                friendly = (
                    attrs.get("friendly_name")
                    if isinstance(attrs, Mapping) and attrs.get("friendly_name")
                    else getattr(state, "name", None)
                )
                if isinstance(friendly, str) and friendly.strip() and friendly.strip() != ent_id:
                    entity_map[ent_id] = f"🏠 {friendly.strip()} ({ent_id})"
                else:
                    entity_map[ent_id] = f"🏠 {ent_id}"

        # Garantit que les entités déjà sélectionnées sont toujours présentes dans les options
        for ent_id in selected_entities:
            if isinstance(ent_id, str) and ent_id and ent_id not in entity_map:
                entity_map[ent_id] = f"🏠 {ent_id}"

        selected_set = set(selected_entities)
        selected_opts = [
            {"value": eid, "label": entity_map[eid]}
            for eid in selected_entities
            if eid in entity_map
        ]
        other_opts = sorted(
            (
                {"value": eid, "label": label}
                for eid, label in entity_map.items()
                if eid not in selected_set
            ),
            key=lambda x: x["label"].lower(),
        )
        return selected_opts + other_opts

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Menu d'accueil 1-clic (Carrousel/Entités HA + 1 bouton 'Personnaliser' par appareil)."""
        if user_input is not None:
            return await self.async_step_carousel(user_input)

        if ha_section is not None:
            customizable_devices = [
                opt
                for opt in self._get_remote_carousel_options(exclude_webhooks=True)
                if not opt["value"].startswith("sevenhugs.control.webhooks:")
            ]
            hass_cfg = getattr(getattr(self, "hass", None), "config", None)
            lang = str(getattr(hass_cfg, "language", "fr") or "fr").lower()
            is_fr = lang.startswith("fr")

            menu_options: dict[str, str] = {
                "carousel": (
                    "🏠 Carrousel & Entités Home Assistant (Ordre, ajouts, suppressions)"
                    if is_fr
                    else "🏠 Carousel & Home Assistant Entities (Order, add, remove)"
                ),
            }
            self._menu_device_map.clear()
            for idx, opt in enumerate(customizable_devices):
                self._menu_device_map[idx] = opt["value"]
                clean_label = opt["label"].replace("📟 ", "")
                prefix = "🎨 Personnaliser : " if is_fr else "🎨 Customize: "
                menu_options[f"custom_device_{idx}"] = f"{prefix}{clean_label}"

            return self.async_show_menu(
                step_id="init",
                menu_options=menu_options,
            )

        return await self._async_render_carousel_form(step_id="init")

    async def async_step_carousel(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Formulaire dédié à la gestion des entités HA, de l'ordre du carrousel et des paramètres avancés."""
        if user_input is not None:
            processed_input = dict(user_input)

            # Dépliage éventuel de la section repliable "advanced_settings" (HA 2024.4+)
            adv = processed_input.pop("advanced_settings", None)
            if isinstance(adv, Mapping):
                for k, v in adv.items():
                    processed_input.setdefault(k, v)
                processed_input.setdefault(CONF_AUTO_SYNC_WEBHOOKS, True)
                processed_input.setdefault(CONF_TRIGGER_RESYNC, True)

            # Séparation automatique entre entités HA et appareils internes de la télécommande
            if CONF_ENTITIES in processed_input and isinstance(
                processed_input[CONF_ENTITIES], (list, tuple, set)
            ):
                submitted_items = [str(x) for x in processed_input[CONF_ENTITIES] if x]
                initial_remote_ids = self._initial_remote_ids
                if initial_remote_ids is None:
                    initial_remote_ids = [
                        opt["value"]
                        for opt in self._get_remote_carousel_options(exclude_webhooks=False)
                    ]

                if initial_remote_ids or any(x.startswith("sevenhugs.") for x in submitted_items):
                    removed_remote = [
                        rid for rid in initial_remote_ids if rid not in submitted_items
                    ]
                    kept_remote = [
                        x for x in submitted_items if x.startswith("sevenhugs.")
                    ]
                    ha_entities = [
                        x for x in submitted_items if not x.startswith("sevenhugs.")
                    ]
                    processed_input[CONF_ENTITIES] = ha_entities
                    if removed_remote:
                        existing_del = list(processed_input.get(CONF_DELETE_DEVICES) or [])
                        processed_input[CONF_DELETE_DEVICES] = list(
                            dict.fromkeys(existing_del + removed_remote)
                        )
                    original_kept_order = [
                        rid for rid in initial_remote_ids if rid not in set(removed_remote)
                    ]
                    if kept_remote and kept_remote != original_kept_order:
                        processed_input[CONF_CAROUSEL_ORDER] = kept_remote

            customize_target = str(processed_input.pop(CONF_CUSTOMIZE_DEVICE, "") or "").strip()
            if customize_target and customize_target != "none":
                self._pending_options = processed_input
                self._selected_custom_device = customize_target
                return await self.async_step_custom_ui()

            return self.async_create_entry(title="", data=processed_input)

        return await self._async_render_carousel_form(step_id="carousel")

    async def _async_render_carousel_form(self, step_id: str = "carousel") -> FlowResult:
        """Construit et retourne le formulaire des entités HA, du carrousel et des paramètres avancés."""
        entry = self._entry
        raw_opts = getattr(entry, "options", None) if entry is not None else None
        options = dict(raw_opts) if isinstance(raw_opts, Mapping) else {}

        raw_entities = options.get(CONF_ENTITIES, DEFAULT_ENTITIES)
        if raw_entities is None:
            ha_entities: list[str] = []
        elif isinstance(raw_entities, (list, tuple, set)):
            ha_entities = [
                str(x)
                for x in raw_entities
                if isinstance(x, str) and x.strip() and not x.strip().startswith("sevenhugs.")
            ]
        else:
            ha_entities = []

        remote_options = self._get_remote_carousel_options(exclude_webhooks=bool(ha_entities))
        remote_ids = [opt["value"] for opt in remote_options]
        self._initial_remote_ids = list(remote_ids)

        ha_options = self._get_ha_entity_options(ha_entities)
        unified_options = remote_options + ha_options
        default_selected = remote_ids + ha_entities

        dropdown_mode = (
            selector.SelectSelectorMode.DROPDOWN
            if hasattr(selector, "SelectSelectorMode")
            else "dropdown"
        )

        raw_polling = options.get(CONF_POLLING_INTERVAL, DEFAULT_POLLING_INTERVAL)
        default_polling = (
            raw_polling
            if isinstance(raw_polling, int) and MIN_POLLING_INTERVAL <= raw_polling <= MAX_POLLING_INTERVAL
            else DEFAULT_POLLING_INTERVAL
        )
        raw_timeout = options.get(CONF_TIMEOUT, DEFAULT_TIMEOUT)
        default_timeout = raw_timeout if isinstance(raw_timeout, int) and raw_timeout > 0 else DEFAULT_TIMEOUT
        raw_trigger = options.get(CONF_TRIGGER_RESYNC, False)
        default_trigger = raw_trigger if isinstance(raw_trigger, bool) else False
        raw_auto_sync = options.get(CONF_AUTO_SYNC_WEBHOOKS, DEFAULT_AUTO_SYNC_WEBHOOKS)
        default_auto_sync = raw_auto_sync if isinstance(raw_auto_sync, bool) else DEFAULT_AUTO_SYNC_WEBHOOKS
        raw_wh_name = options.get(CONF_WEBHOOK_SCREEN_NAME, DEFAULT_WEBHOOK_SCREEN_NAME)
        default_wh_name = (
            raw_wh_name.strip()
            if isinstance(raw_wh_name, str) and raw_wh_name.strip()
            else DEFAULT_WEBHOOK_SCREEN_NAME
        )
        raw_pin_first = options.get(CONF_PIN_HA_FIRST, DEFAULT_PIN_HA_FIRST)
        default_pin_first = raw_pin_first if isinstance(raw_pin_first, bool) else DEFAULT_PIN_HA_FIRST

        unified_selector = (
            selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=unified_options,
                    multiple=True,
                    custom_value=True,
                    mode=dropdown_mode,
                )
            )
            if unified_options
            else selector.EntitySelector(
                selector.EntitySelectorConfig(
                    multiple=True,
                    domain=list(DEFAULT_EXPOSED_DOMAINS),
                )
            )
        )

        if ha_section is not None:
            data_schema = vol.Schema({
                vol.Optional(
                    CONF_ENTITIES,
                    default=default_selected,
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=unified_options,
                        multiple=True,
                        custom_value=True,
                        mode=dropdown_mode,
                    )
                ),
                vol.Optional("advanced_settings"): ha_section(
                    vol.Schema({
                        vol.Optional(
                            CONF_WEBHOOK_SCREEN_NAME,
                            default=default_wh_name,
                        ): str,
                        vol.Optional(
                            CONF_PIN_HA_FIRST,
                            default=default_pin_first,
                        ): bool,
                        vol.Optional(
                            CONF_POLLING_INTERVAL,
                            default=default_polling,
                        ): vol.All(
                            vol.Coerce(int),
                            vol.Range(min=MIN_POLLING_INTERVAL, max=MAX_POLLING_INTERVAL),
                        ),
                        vol.Optional(
                            CONF_TIMEOUT,
                            default=default_timeout,
                        ): vol.All(vol.Coerce(int), vol.Range(min=1, max=60)),
                    }),
                    {"collapsed": True},
                ),
            })
        else:
            data_schema = vol.Schema({
                vol.Optional(
                    CONF_ENTITIES,
                    default=default_selected,
                ): unified_selector,
                vol.Optional(
                    CONF_DELETE_DEVICES,
                    default=[],
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=remote_options,
                        multiple=True,
                        custom_value=True,
                        mode=dropdown_mode,
                    )
                ),
                vol.Optional(
                    CONF_TRIGGER_RESYNC,
                    default=default_trigger,
                ): selector.BooleanSelector() if hasattr(selector, "BooleanSelector") else bool,
                vol.Optional(
                    CONF_POLLING_INTERVAL,
                    default=default_polling,
                ): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=MIN_POLLING_INTERVAL, max=MAX_POLLING_INTERVAL),
                ),
                vol.Optional(
                    CONF_AUTO_SYNC_WEBHOOKS,
                    default=default_auto_sync,
                ): bool,
                vol.Optional(
                    CONF_TIMEOUT,
                    default=default_timeout,
                ): int,
            })

        return self.async_show_form(
            step_id=step_id,
            data_schema=data_schema,
        )

    async def async_step_custom_ui(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Étape graphique de personnalisation d'un écran et de sa grille 6x12 (Jalon v0.6)."""
        comp_id = self._selected_custom_device
        client, carousel = self._get_runtime_client_and_carousel()
        errors: dict[str, str] = {}

        # Recherche des métadonnées actuelles dans le carrousel
        current_item = next(
            (item for item in carousel if isinstance(item, Mapping) and str(item.get("id")) == comp_id),
            {},
        )
        default_title = str(current_item.get("name") or comp_id)
        default_hidden = bool(current_item.get("hidden", False))

        if user_input is not None:
            action = str(user_input.get("custom_ui_action") or "customize").strip()
            screen_title = str(user_input.get("screen_title") or default_title).strip()
            screen_hidden = bool(user_input.get("screen_hidden", False))
            top_key = str(user_input.get("top_key") or "power").strip()
            main_widget = str(user_input.get("main_widget") or "none").strip()
            raw_buttons = user_input.get("button_keys") or []
            button_keys = [str(k).strip() for k in raw_buttons if isinstance(k, str) and k.strip()]

            if client is not None:
                try:
                    if action == "restore":
                        await client.async_restore_custom_ui(comp_id)
                    elif main_widget != "none" or button_keys:
                        existing_ui: dict[str, Any] | None = None
                        available_commands: list[dict[str, Any]] = []
                        try:
                            existing_ui = await client.async_get_custom_ui(comp_id)
                        except Exception:
                            existing_ui = None
                        try:
                            available_commands = await client.async_get_device_commands(comp_id)
                        except Exception:
                            available_commands = []

                        widgets_list: list[dict[str, Any]] = []
                        if main_widget and main_widget != "none":
                            widgets_list.append({"type": main_widget})
                        for bkey in button_keys:
                            widgets_list.append({"type": "button", "key": bkey})

                        payload = build_custom_ui_payload(
                            comp_id,
                            widgets=widgets_list,
                            top_key=top_key,
                            existing_ui=existing_ui,
                            available_commands=available_commands,
                        )
                        await client.async_set_custom_ui(comp_id, payload)

                    # Mise à jour éventuelle du nom et de la visibilité dans le carrousel
                    if screen_title != default_title or screen_hidden != default_hidden:
                        await client.async_update_carousel_order(
                            [{"id": comp_id, "name": screen_title, "hidden": screen_hidden}]
                        )
                except Exception as err:
                    _LOGGER.warning("Erreur lors de la personnalisation de l'écran %s : %s", comp_id, err)
                    errors["base"] = ERROR_CANNOT_CONNECT

            if not errors:
                return self.async_create_entry(title="", data=self._pending_options)

        # Chargement en direct des commandes et de la disposition actuelle de l'appareil
        cmd_options: list[dict[str, str]] = []
        default_top_key = "power"
        default_main_widget = "volume_channel"
        default_buttons: list[str] = []

        if client is not None and comp_id:
            try:
                raw_cmds = await client.async_get_device_commands(comp_id)
                seen_keys: set[str] = set()
                for grp in raw_cmds:
                    if isinstance(grp, Mapping):
                        clist = grp.get("commands")
                        if isinstance(clist, list):
                            for c in clist:
                                if isinstance(c, Mapping) and c.get("key"):
                                    k = str(c["key"])
                                    if k not in seen_keys:
                                        seen_keys.add(k)
                                        label = f"{c.get('name') or k} ({k})"
                                        cmd_options.append({"value": k, "label": label})
            except Exception:
                pass

            try:
                cur_ui = await client.async_get_custom_ui(comp_id)
                layout = cur_ui.get("layout", {}) if isinstance(cur_ui, Mapping) else {}
                top = layout.get("top", {}) if isinstance(layout, Mapping) else {}
                top_ctrls = top.get("controls", []) if isinstance(top, Mapping) else []
                if isinstance(top_ctrls, list) and top_ctrls and isinstance(top_ctrls[0], Mapping):
                    t_touch = top_ctrls[0].get("touch", {})
                    if isinstance(t_touch, Mapping) and t_touch.get("key"):
                        default_top_key = str(t_touch["key"])

                frags = layout.get("fragments", []) if isinstance(layout, Mapping) else []
                if isinstance(frags, list) and frags and isinstance(frags[0], Mapping):
                    screens = frags[0].get("screens", [])
                    found_main = "none"
                    found_btns: list[str] = []
                    if isinstance(screens, list):
                        for scr in screens:
                            if not isinstance(scr, Mapping):
                                continue
                            for w in scr.get("widgets", []) or []:
                                if not isinstance(w, Mapping):
                                    continue
                                wtype = str(w.get("type") or "")
                                if wtype in ("volume_channel", "navigation", "arrows_trackpad", "numpad", "abcd"):
                                    if found_main == "none":
                                        found_main = wtype
                                elif wtype == "button":
                                    w_ctrls = w.get("controls", [])
                                    if isinstance(w_ctrls, list) and w_ctrls and isinstance(w_ctrls[0], Mapping):
                                        bt = w_ctrls[0].get("touch", {})
                                        if isinstance(bt, Mapping) and bt.get("key"):
                                            found_btns.append(str(bt["key"]))
                    if found_main != "none" or found_btns:
                        default_main_widget = found_main
                        default_buttons = found_btns
            except Exception:
                pass

        if not cmd_options:
            for fallback_k, fallback_lbl in (
                ("power", "Power (power)"),
                ("mute", "Mute (mute)"),
                ("vol_up", "Vol up (vol_up)"),
                ("vol_down", "Vol down (vol_down)"),
                ("play", "Play (play)"),
                ("pause", "Pause (pause)"),
                ("stop", "Stop (stop)"),
            ):
                cmd_options.append({"value": fallback_k, "label": fallback_lbl})

        dropdown_mode = (
            selector.SelectSelectorMode.DROPDOWN
            if hasattr(selector, "SelectSelectorMode")
            else "dropdown"
        )

        action_options = [
            {"value": "customize", "label": "🎨 Personnaliser la grille 6x12 / Customize 6x12 grid"},
            {"value": "restore", "label": "🔄 Restaurer l'écran d'origine / Restore factory layout"},
        ]
        main_widget_options = [
            {"value": "volume_channel", "label": "🔊 Volume +/- & Chaîne +/- (6x6)"},
            {"value": "navigation", "label": "🧭 Croix directionnelle + OK (6x6)"},
            {"value": "arrows_trackpad", "label": "👆 Pavé tactile Trackpad (6x6)"},
            {"value": "numpad", "label": "🔢 Pavé numérique 0-9 + OK (6x8)"},
            {"value": "abcd", "label": "🔤 Barre 4 touches A / B / C / D (6x2)"},
            {"value": "none", "label": "— Aucun grand bloc (boutons 2x2 uniquement) —"},
        ]

        custom_ui_schema = vol.Schema({
            vol.Optional("custom_ui_action", default="customize"): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=action_options,
                    multiple=False,
                    custom_value=False,
                    mode=dropdown_mode,
                )
            ),
            vol.Optional("screen_title", default=default_title): str,
            vol.Optional("screen_hidden", default=default_hidden): bool,
            vol.Optional("top_key", default=default_top_key): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=cmd_options,
                    multiple=False,
                    custom_value=True,
                    mode=dropdown_mode,
                )
            ),
            vol.Optional("main_widget", default=default_main_widget): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=main_widget_options,
                    multiple=False,
                    custom_value=False,
                    mode=dropdown_mode,
                )
            ),
            vol.Optional("button_keys", default=default_buttons): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=cmd_options,
                    multiple=True,
                    custom_value=True,
                    mode=dropdown_mode,
                )
            ),
        })

        return self.async_show_form(
            step_id="custom_ui",
            data_schema=custom_ui_schema,
            errors=errors,
            description_placeholders={"device_name": default_title},
        )


# Alias rétro-compatibles
SevenhugsConfigFlow = SmartRemoteConfigFlow
SevenhugsOptionsFlowHandler = SmartRemoteOptionsFlowHandler
