"""Services Home Assistant de Smart Remote Rebirth (carrousel et grilles Custom UI 6x12).

Les services sont enregistrés une seule fois dans ``async_setup`` (et non à chaque ConfigEntry),
conformément aux règles Home Assistant : ils restent déclarés même sans télécommande chargée et
renvoient alors une erreur explicite. Chaque service valide ses paramètres par un schéma
probatio (le fork de voluptuous de Home Assistant) avant exécution.
"""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.core import HomeAssistant, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

try:
    import probatio as vol
except ImportError:  # Home Assistant antérieur à probatio, le fork de voluptuous qu'il utilise désormais
    import voluptuous as vol  # type: ignore[no-redef]

from .backup import async_load_backup
from .const import (
    CONF_PIN_HA_FIRST,
    CONF_WEBHOOK_SCREEN_NAME,
    DOMAIN,
    SERVICE_RESTORE_CUSTOM_UI_LAYOUT,
    SERVICE_RESTORE_SCREENS,
    SERVICE_SET_CAROUSEL_ORDER,
    SERVICE_SET_CUSTOM_UI_LAYOUT,
)
from .custom_ui import build_custom_ui_payload, resolve_component_id_from_carousel
from .entry_updates import async_update_entry_without_reload
from .runtime import SmartRemoteData

_LOGGER = logging.getLogger(__name__)

ATTR_ENTRY_ID = "entry_id"
ATTR_ITEMS = "items"
ATTR_CAROUSEL_ORDER = "carousel_order"  # Alias rétro-compatible de "items"
ATTR_DEVICE = "device"
ATTR_COMPONENT_ID = "component_id"  # Alias rétro-compatible de "device"
ATTR_WIDGETS = "widgets"
ATTR_SCREENS = "screens"
ATTR_RAW_LAYOUT = "raw_layout"
ATTR_TOP_KEY = "top_key"
ATTR_TOP_ICON = "top_icon"

DEFAULT_TOP_KEY = "power"
DEFAULT_TOP_ICON = "speakers"


# ============================================================================
# 1. VALIDATEURS (fonctions simples, compatibles avec probatio comme avec voluptuous)
# ============================================================================

def _non_empty_string(value: Any) -> str:
    """Chaîne non vide, débarrassée des espaces de début et de fin."""
    if isinstance(value, str) and value.strip():
        return value.strip()
    raise vol.Invalid(f"Chaîne non vide attendue, reçu {value!r}")


def _boolean(value: Any) -> bool:
    """Booléen, en acceptant aussi les écritures textuelles usuelles des automatisations YAML."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "on", "yes", "1"):
            return True
        if lowered in ("false", "off", "no", "0"):
            return False
    raise vol.Invalid(f"Booléen attendu, reçu {value!r}")


def _carousel_items(value: Any) -> list[str | dict[str, Any]]:
    """Liste d'écrans : noms ou identifiants (chaînes), ou objets avec au moins un « id »."""
    if not isinstance(value, list):
        raise vol.Invalid(f"Liste d'écrans attendue, reçu {type(value).__name__}")
    items: list[str | dict[str, Any]] = []
    for item in value:
        if isinstance(item, str) and item.strip():
            items.append(item.strip())
        elif isinstance(item, Mapping) and isinstance(item.get("id"), str) and item["id"].strip():
            items.append(dict(item))
        else:
            raise vol.Invalid(f"Écran invalide (chaîne ou objet avec un « id » attendu) : {item!r}")
    return items


def _list_of_dicts(value: Any) -> list[dict[str, Any]]:
    """Liste d'objets (widgets ou écrans)."""
    if isinstance(value, list) and all(isinstance(item, Mapping) for item in value):
        return [dict(item) for item in value]
    raise vol.Invalid(f"Liste d'objets attendue, reçu {value!r}")


def _dict(value: Any) -> dict[str, Any]:
    """Objet (dictionnaire)."""
    if isinstance(value, Mapping):
        return dict(value)
    raise vol.Invalid(f"Objet attendu, reçu {type(value).__name__}")


def _merge_alias(new_key: str, old_key: str) -> Any:
    """Recopie un ancien nom de paramètre vers le nouveau s'il est seul renseigné."""

    def validate(data: dict[str, Any]) -> dict[str, Any]:
        if new_key not in data and old_key in data:
            data[new_key] = data[old_key]
        data.pop(old_key, None)
        return data

    return validate


def _require_device(data: dict[str, Any]) -> dict[str, Any]:
    """Le paramètre « device » (ou son alias « component_id ») est obligatoire."""
    if ATTR_DEVICE not in data:
        raise vol.Invalid("Le paramètre « device » est requis")
    return data


_ENTRY_ID_FIELD = {vol.Optional(ATTR_ENTRY_ID): _non_empty_string}
_DEVICE_FIELDS = {
    vol.Optional(ATTR_DEVICE): _non_empty_string,
    vol.Optional(ATTR_COMPONENT_ID): _non_empty_string,
}

SET_CAROUSEL_ORDER_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Optional(ATTR_ITEMS): _carousel_items,
            vol.Optional(ATTR_CAROUSEL_ORDER): _carousel_items,
            vol.Optional(CONF_WEBHOOK_SCREEN_NAME): _non_empty_string,
            vol.Optional(CONF_PIN_HA_FIRST): _boolean,
            **_ENTRY_ID_FIELD,
        }
    ),
    _merge_alias(ATTR_ITEMS, ATTR_CAROUSEL_ORDER),
)

SET_CUSTOM_UI_LAYOUT_SCHEMA = vol.All(
    vol.Schema(
        {
            **_DEVICE_FIELDS,
            vol.Optional(ATTR_WIDGETS): _list_of_dicts,
            vol.Optional(ATTR_SCREENS): _list_of_dicts,
            vol.Optional(ATTR_RAW_LAYOUT): _dict,
            vol.Optional(ATTR_TOP_KEY): _non_empty_string,
            vol.Optional(ATTR_TOP_ICON): _non_empty_string,
            **_ENTRY_ID_FIELD,
        }
    ),
    _merge_alias(ATTR_DEVICE, ATTR_COMPONENT_ID),
    _require_device,
)

RESTORE_CUSTOM_UI_LAYOUT_SCHEMA = vol.All(
    vol.Schema({**_DEVICE_FIELDS, **_ENTRY_ID_FIELD}),
    _merge_alias(ATTR_DEVICE, ATTR_COMPONENT_ID),
    _require_device,
)

RESTORE_SCREENS_SCHEMA = vol.Schema(_ENTRY_ID_FIELD)


# ============================================================================
# 2. RÉSOLUTION DE LA TÉLÉCOMMANDE CIBLE
# ============================================================================

def resolve_runtime_data(hass: HomeAssistant, entry_id: str | None = None) -> SmartRemoteData:
    """Résout le conteneur d'exécution de la télécommande ciblée par un appel de service.

    Sans ``entry_id``, l'appel n'est accepté que si une seule télécommande est chargée :
    avec plusieurs, choisir arbitrairement la première risquerait de modifier la mauvaise.
    """
    loaded: dict[str, SmartRemoteData] = {
        entry.entry_id: entry.runtime_data for entry in hass.config_entries.async_loaded_entries(DOMAIN)
    }
    if not loaded:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_remote_loaded")

    if entry_id:
        target = loaded.get(entry_id)
        if target is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="remote_not_loaded",
                translation_placeholders={"entry_id": entry_id},
            )
        return target

    if len(loaded) > 1:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="several_remotes",
            translation_placeholders={"entry_ids": ", ".join(sorted(loaded))},
        )
    return next(iter(loaded.values()))


def _carousel_from_runtime(runtime_data: SmartRemoteData) -> list[dict[str, Any]]:
    """Extrait la liste carousel_order en cache du coordinateur si disponible."""
    coord_data = runtime_data.coordinator.data
    if isinstance(coord_data, Mapping):
        raw_settings = coord_data.get("raw_settings")
        if isinstance(raw_settings, Mapping) and isinstance(raw_settings.get("carousel_order"), list):
            return list(raw_settings["carousel_order"])
    return []


async def _async_resolve_component_id(client: Any, runtime_data: SmartRemoteData, target: str) -> str:
    """Résout un nom d'écran ou un component_id à partir du carrousel (cache, sinon télécommande)."""
    carousel = _carousel_from_runtime(runtime_data)
    if not carousel:
        settings = await client.async_request("GET", "/api/settings")
        if isinstance(settings, Mapping) and isinstance(settings.get("carousel_order"), list):
            carousel = list(settings["carousel_order"])
    return resolve_component_id_from_carousel(target, carousel)


# ============================================================================
# 3. HANDLERS
# ============================================================================

def _call_data(call: Any) -> dict[str, Any]:
    data = getattr(call, "data", None) or getattr(call, "service_data", None) or {}
    return dict(data) if isinstance(data, Mapping) else {}


async def _async_handle_set_carousel_order(hass: HomeAssistant, call: Any) -> None:
    data = _call_data(call)
    runtime_data = resolve_runtime_data(hass, data.get(ATTR_ENTRY_ID))
    client = runtime_data.client
    coordinator = runtime_data.coordinator

    try:
        await client.async_update_carousel_order(
            data.get(ATTR_ITEMS),
            webhook_screen_name=data.get(CONF_WEBHOOK_SCREEN_NAME),
            pin_ha_first=data.get(CONF_PIN_HA_FIRST, False),
        )
        await coordinator.async_request_refresh()
    except Exception as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="carousel_update_failed",
            translation_placeholders={"error": str(err)},
        ) from err


async def _async_handle_set_custom_ui_layout(hass: HomeAssistant, call: Any) -> None:
    data = _call_data(call)
    runtime_data = resolve_runtime_data(hass, data.get(ATTR_ENTRY_ID))
    client = runtime_data.client
    target = data[ATTR_DEVICE]

    try:
        component_id = await _async_resolve_component_id(client, runtime_data, target)
        raw_layout = data.get(ATTR_RAW_LAYOUT)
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
            widgets=data.get(ATTR_WIDGETS),
            screens=data.get(ATTR_SCREENS),
            raw_layout=raw_layout,
            top_key=data.get(ATTR_TOP_KEY, DEFAULT_TOP_KEY),
            top_icon=data.get(ATTR_TOP_ICON, DEFAULT_TOP_ICON),
            existing_ui=existing_ui,
            available_commands=available_commands,
        )
        await client.async_set_custom_ui(component_id, payload)
    except HomeAssistantError:
        raise
    except Exception as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="custom_ui_failed",
            translation_placeholders={"device": str(target), "error": str(err)},
        ) from err


async def _async_handle_restore_custom_ui_layout(hass: HomeAssistant, call: Any) -> None:
    data = _call_data(call)
    runtime_data = resolve_runtime_data(hass, data.get(ATTR_ENTRY_ID))
    client = runtime_data.client
    target = data[ATTR_DEVICE]

    try:
        component_id = await _async_resolve_component_id(client, runtime_data, target)
        await client.async_restore_custom_ui(component_id)
    except HomeAssistantError:
        raise
    except Exception as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="custom_ui_restore_failed",
            translation_placeholders={"device": str(target), "error": str(err)},
        ) from err


async def _async_handle_restore_screens(hass: HomeAssistant, call: Any) -> ServiceResponse:
    """Réécrit les écrans de la dernière sauvegarde (bouton « Sauvegarder la configuration »)."""
    data = _call_data(call)
    runtime_data = resolve_runtime_data(hass, data.get(ATTR_ENTRY_ID))
    entry_id = runtime_data.coordinator.entry.entry_id
    backup = await async_load_backup(hass, entry_id)
    if backup is None or "screens" not in backup:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_screens_backup")
    screens = backup["screens"]

    try:
        result = await runtime_data.client.async_restore_screens(dict(screens))
    except Exception as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="screens_restore_failed",
            translation_placeholders={"error": str(err)},
        ) from err

    # Le titre de l'écran Home Assistant est un réglage de l'intégration, réappliqué à chaque envoi des
    # boutons : il suit le nom restauré, sans recharger l'intégration (qui renverrait les boutons)
    webhook_screen_name = result.pop("webhook_screen_name", None)
    entry = runtime_data.coordinator.entry
    if webhook_screen_name and entry.options.get(CONF_WEBHOOK_SCREEN_NAME) != webhook_screen_name:
        async_update_entry_without_reload(
            hass, entry, options={**entry.options, CONF_WEBHOOK_SCREEN_NAME: webhook_screen_name}
        )

    if result["missing"]:
        _LOGGER.warning(
            "Écrans absents de la télécommande, non restaurés : %s", ", ".join(result["missing"])
        )
    _LOGGER.info(
        "Sauvegarde du %s restaurée : %d écrans, %d grilles",
        backup["saved_at"],
        result["screens"],
        result["layouts"],
    )
    await runtime_data.coordinator.async_request_refresh()
    return {**result, "saved_at": backup["saved_at"]}


SERVICES: tuple[tuple[str, Any, Any, SupportsResponse], ...] = (
    (SERVICE_SET_CAROUSEL_ORDER, _async_handle_set_carousel_order, SET_CAROUSEL_ORDER_SCHEMA, SupportsResponse.NONE),
    (SERVICE_SET_CUSTOM_UI_LAYOUT, _async_handle_set_custom_ui_layout, SET_CUSTOM_UI_LAYOUT_SCHEMA, SupportsResponse.NONE),
    (
        SERVICE_RESTORE_CUSTOM_UI_LAYOUT,
        _async_handle_restore_custom_ui_layout,
        RESTORE_CUSTOM_UI_LAYOUT_SCHEMA,
        SupportsResponse.NONE,
    ),
    (SERVICE_RESTORE_SCREENS, _async_handle_restore_screens, RESTORE_SCREENS_SCHEMA, SupportsResponse.OPTIONAL),
)


def async_setup_services(hass: HomeAssistant) -> None:
    """Enregistre les services de l'intégration (appelé une seule fois depuis async_setup)."""
    for service_name, handler, schema, supports_response in SERVICES:

        async def _service(call: Any, _handler: Any = handler) -> ServiceResponse:
            result: ServiceResponse = await _handler(hass, call)
            return result

        hass.services.async_register(
            DOMAIN, service_name, _service, schema=schema, supports_response=supports_response
        )
