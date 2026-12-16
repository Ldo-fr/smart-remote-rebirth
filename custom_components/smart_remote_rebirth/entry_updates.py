"""Mises à jour internes d'une ConfigEntry sans rechargement de l'intégration.

Home Assistant appelle l'écouteur de mise à jour (``update_listener``) à chaque modification de la
ConfigEntry, ce qui recharge l'intégration. Les mises à jour faites par l'intégration elle-même
(clôture de la migration du webhook, effacement des options à usage unique) ne doivent pas en
provoquer : elles enregistrent les options attendues dans ``_skip_reload_if_options``, et l'écouteur
ne recharge pas tant que les options sont identiques. Un vrai changement d'options par
l'utilisateur recharge toujours.
"""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# Clés internes du conteneur d'exécution (hass.data[DOMAIN][entry_id])
OPTIONS_AT_SETUP = "_options_at_setup"
SKIP_RELOAD_IF_OPTIONS = "_skip_reload_if_options"

# Valeur sentinelle : supprimer l'option au lieu de lui affecter une valeur
REMOVE = object()


def _runtime_dict(hass: Any, entry: Any) -> dict[str, Any] | None:
    domain_data = getattr(hass, "data", {}).get(DOMAIN, {}) if hasattr(hass, "data") else {}
    runtime_data = domain_data.get(entry.entry_id) if isinstance(domain_data, Mapping) else None
    return runtime_data if isinstance(runtime_data, dict) else None


def _current_options(entry: Any) -> dict[str, Any]:
    raw_options = getattr(entry, "options", None)
    return dict(raw_options) if isinstance(raw_options, Mapping) else {}


def async_update_entry_without_reload(
    hass: Any,
    entry: Any,
    *,
    data: Mapping[str, Any] | None = None,
    options: Mapping[str, Any] | None = None,
) -> None:
    """Met à jour ``entry.data`` et/ou ``entry.options`` sans recharger l'intégration."""
    runtime_data = _runtime_dict(hass, entry)
    if runtime_data is not None:
        if options is not None:
            runtime_data[OPTIONS_AT_SETUP] = dict(options)
        if isinstance(runtime_data.get(OPTIONS_AT_SETUP), dict):
            runtime_data[SKIP_RELOAD_IF_OPTIONS] = runtime_data[OPTIONS_AT_SETUP]

    kwargs: dict[str, Any] = {}
    if data is not None:
        kwargs["data"] = dict(data)
    if options is not None:
        kwargs["options"] = dict(options)
    if not kwargs:
        return

    config_entries = getattr(hass, "config_entries", None)
    if config_entries is not None and hasattr(config_entries, "async_update_entry"):
        config_entries.async_update_entry(entry, **kwargs)
        return
    for key, value in kwargs.items():
        setattr(entry, key, value)


def should_skip_reload(hass: Any, entry: Any) -> bool:
    """True si les options n'ont pas changé depuis la dernière mise à jour interne."""
    runtime_data = _runtime_dict(hass, entry)
    if runtime_data is None:
        return False
    expected = runtime_data.get(SKIP_RELOAD_IF_OPTIONS)
    return expected is not None and expected == _current_options(entry)


def async_clear_one_shot_options(hass: Any, entry: Any, resets: Mapping[str, Any]) -> bool:
    """Remet à zéro des options « à usage unique » une fois l'action correspondante effectuée.

    ``resets`` associe chaque option à sa valeur de repos (ou ``REMOVE`` pour la supprimer).
    Rien n'est modifié si l'utilisateur a changé les options depuis le setup : un rechargement est
    alors en cours et ses nouvelles demandes ne doivent pas être effacées. Retourne True si les
    options ont été modifiées.
    """
    current = _current_options(entry)
    runtime_data = _runtime_dict(hass, entry)
    at_setup = runtime_data.get(OPTIONS_AT_SETUP) if runtime_data is not None else None
    if at_setup is not None and at_setup != current:
        return False

    updated = dict(current)
    for key, rest_value in resets.items():
        if rest_value is REMOVE:
            updated.pop(key, None)
        elif key in updated:
            updated[key] = rest_value
    if updated == current:
        return False

    async_update_entry_without_reload(hass, entry, options=updated)
    _LOGGER.debug("Options à usage unique remises à zéro pour %s : %s", entry.entry_id, list(resets))
    return True
