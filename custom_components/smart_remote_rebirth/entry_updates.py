"""Mises à jour internes d'une ConfigEntry sans rechargement de l'intégration.

Home Assistant appelle l'écouteur de mise à jour (``update_listener``) à chaque modification de la
ConfigEntry, ce qui recharge l'intégration. Les mises à jour faites par l'intégration elle-même
(clôture de la migration du webhook, effacement des options à usage unique) ne doivent pas en
provoquer : elles enregistrent les options attendues dans ``skip_reload_if_options``, et l'écouteur
ne recharge pas tant que les options sont identiques. Un vrai changement d'options par
l'utilisateur recharge toujours.
"""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .runtime import get_runtime_data

_LOGGER = logging.getLogger(__name__)

# Valeur sentinelle : supprimer l'option au lieu de lui affecter une valeur
REMOVE = object()


def async_update_entry_without_reload(
    hass: HomeAssistant,
    entry: ConfigEntry,
    *,
    data: Mapping[str, Any] | None = None,
    options: Mapping[str, Any] | None = None,
) -> None:
    """Met à jour ``entry.data`` et/ou ``entry.options`` sans recharger l'intégration."""
    runtime_data = get_runtime_data(hass, entry.entry_id)
    if runtime_data is not None:
        if options is not None:
            runtime_data.options_at_setup = dict(options)
        if runtime_data.options_at_setup is not None:
            runtime_data.skip_reload_if_options = runtime_data.options_at_setup

    kwargs: dict[str, Any] = {}
    if data is not None:
        kwargs["data"] = dict(data)
    if options is not None:
        kwargs["options"] = dict(options)
    if kwargs:
        hass.config_entries.async_update_entry(entry, **kwargs)


def should_skip_reload(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """True si les options n'ont pas changé depuis la dernière mise à jour interne."""
    runtime_data = get_runtime_data(hass, entry.entry_id)
    if runtime_data is None:
        return False
    expected = runtime_data.skip_reload_if_options
    return expected is not None and expected == dict(entry.options)


def async_clear_one_shot_options(hass: HomeAssistant, entry: ConfigEntry, resets: Mapping[str, Any]) -> bool:
    """Remet à zéro des options « à usage unique » une fois l'action correspondante effectuée.

    ``resets`` associe chaque option à sa valeur de repos (ou ``REMOVE`` pour la supprimer).
    Rien n'est modifié si l'utilisateur a changé les options depuis le setup : un rechargement est
    alors en cours et ses nouvelles demandes ne doivent pas être effacées. Retourne True si les
    options ont été modifiées.
    """
    current = dict(entry.options)
    runtime_data = get_runtime_data(hass, entry.entry_id)
    at_setup = runtime_data.options_at_setup if runtime_data is not None else None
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
