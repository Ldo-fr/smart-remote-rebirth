"""Écrans Home Assistant de la télécommande : lecture des options, migration et ordre du carrousel.

Chaque écran (``{"id", "name", "entities", "hidden"}`` dans ``entry.options[screens]``) devient un appareil Webhooks
sur la télécommande. L'identifiant de l'écran est stable ; celui de l'appareil change à chaque envoi de
ses boutons et est suivi dans ``entry.data[pushed_screens]``.
"""

from __future__ import annotations

from collections.abc import Mapping
import secrets
from typing import Any, TypedDict

from .const import (
    CONF_CAROUSEL_ORDER,
    CONF_ENTITIES,
    CONF_PUSHED_SCREENS,
    CONF_SCREENS,
    CONF_WEBHOOK_SCREEN_NAME,
    DEFAULT_WEBHOOK_SCREEN_NAME,
    HA_SCREEN_TOKEN,
)

WEBHOOKS_PREFIX = "sevenhugs.control.webhooks:"
# Option d'avant la 0.13 : épinglait l'unique écran Home Assistant en tête du carrousel
_LEGACY_PIN_HA_FIRST = "pin_ha_first"


class Screen(TypedDict):
    """Écran Home Assistant tel qu'enregistré dans les options."""

    id: str
    name: str
    entities: list[str]
    hidden: bool


class PushedScreen(TypedDict):
    """Appareil Webhooks créé pour un écran, et empreinte des boutons envoyés."""

    device: str
    fingerprint: str


def new_screen_id() -> str:
    """Identifiant d'un nouvel écran."""
    return secrets.token_hex(4)


def screen_token(screen_id: str) -> str:
    """Référence d'un écran Home Assistant dans l'ordre du carrousel."""
    return f"{HA_SCREEN_TOKEN}{screen_id}"


def _clean_entities(raw: Any) -> list[str]:
    if not isinstance(raw, (list, tuple)):
        return []
    entities: list[str] = []
    for item in raw:
        if isinstance(item, str) and "." in item and not item.strip().startswith("sevenhugs."):
            entity_id = item.strip()
            if entity_id not in entities:
                entities.append(entity_id)
    return entities


def get_screens(options: Mapping[str, Any]) -> list[Screen]:
    """Écrans Home Assistant valides des options, dans l'ordre où l'utilisateur les a créés."""
    raw = options.get(CONF_SCREENS)
    screens: list[Screen] = []
    seen: set[str] = set()
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, Mapping):
            continue
        screen_id = item.get("id")
        if not isinstance(screen_id, str) or not screen_id or screen_id in seen:
            continue
        name = item.get("name")
        seen.add(screen_id)
        screens.append({
            "id": screen_id,
            "name": name.strip() if isinstance(name, str) and name.strip() else DEFAULT_WEBHOOK_SCREEN_NAME,
            "entities": _clean_entities(item.get("entities")),
            "hidden": item.get("hidden") is True,
        })
    return screens


def all_screen_entities(options: Mapping[str, Any]) -> set[str]:
    """Entités de tous les écrans, en minuscules : seules celles-ci peuvent être pilotées par le webhook."""
    return {entity.lower() for screen in get_screens(options) for entity in screen["entities"]}


def get_pushed_screens(data: Mapping[str, Any]) -> dict[str, PushedScreen]:
    """Appareils Webhooks créés par les derniers envois réussis, par identifiant d'écran."""
    raw = data.get(CONF_PUSHED_SCREENS)
    pushed: dict[str, PushedScreen] = {}
    for screen_id, state in (raw.items() if isinstance(raw, Mapping) else []):
        if not isinstance(state, Mapping):
            continue
        device = state.get("device")
        fingerprint = state.get("fingerprint")
        if isinstance(device, str) and device.startswith(WEBHOOKS_PREFIX):
            pushed[str(screen_id)] = {
                "device": device,
                "fingerprint": fingerprint if isinstance(fingerprint, str) else "",
            }
    return pushed


def carousel_layout(
    options: Mapping[str, Any], devices: Mapping[str, str]
) -> tuple[list[str | dict[str, Any]] | None, dict[str, str]]:
    """Ordre à appliquer au carrousel, avec la visibilité et les noms des écrans Home Assistant.

    ``devices`` associe chaque écran à son appareil Webhooks actuel. Sans ordre enregistré, les écrans
    Home Assistant passent en tête. Un écran absent de la télécommande est ignoré.
    """
    screens = get_screens(options)
    names = {devices[s["id"]]: s["name"] for s in screens if s["id"] in devices}
    specs: dict[str, dict[str, Any]] = {
        s["id"]: {"id": devices[s["id"]], "hidden": s["hidden"]} for s in screens if s["id"] in devices
    }
    raw_order = options.get(CONF_CAROUSEL_ORDER)
    if not isinstance(raw_order, list):
        return list(specs.values()) or None, names

    ordered: list[str | dict[str, Any]] = []
    for token in raw_order:
        if not isinstance(token, str) or not token:
            continue
        if token.startswith(HA_SCREEN_TOKEN):
            spec = specs.get(token[len(HA_SCREEN_TOKEN):])
            if spec is not None:
                ordered.append(spec)
        elif not token.startswith(WEBHOOKS_PREFIX):
            ordered.append(token)
    return ordered or None, names


def migrate_legacy_options(options: Mapping[str, Any], data: Mapping[str, Any]) -> dict[str, Any]:
    """Convertit les options d'avant la 0.13 (un seul écran Home Assistant) en liste d'écrans."""
    migrated = {
        key: value
        for key, value in options.items()
        if key not in (CONF_ENTITIES, CONF_WEBHOOK_SCREEN_NAME, _LEGACY_PIN_HA_FIRST)
    }
    if CONF_SCREENS in options:
        return migrated

    raw_entities = options.get(CONF_ENTITIES) if CONF_ENTITIES in options else data.get(CONF_ENTITIES)
    raw_name = options.get(CONF_WEBHOOK_SCREEN_NAME)
    screen: Screen = {
        "id": new_screen_id(),
        "name": raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else DEFAULT_WEBHOOK_SCREEN_NAME,
        "entities": _clean_entities(raw_entities),
        "hidden": False,
    }
    migrated[CONF_SCREENS] = [screen]

    old_order = options.get(CONF_CAROUSEL_ORDER)
    kept = [
        item for item in (old_order if isinstance(old_order, list) else [])
        if isinstance(item, str) and item and not item.startswith(WEBHOOKS_PREFIX)
    ]
    if options.get(_LEGACY_PIN_HA_FIRST, True) is not False:
        migrated[CONF_CAROUSEL_ORDER] = [screen_token(screen["id"]), *kept]
    else:
        # L'écran n'était pas épinglé : il garde sa place, après les écrans ordonnés
        migrated[CONF_CAROUSEL_ORDER] = kept
    return migrated
