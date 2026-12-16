"""Fixtures communes des tests exécutés contre un vrai Home Assistant.

Ces tests tournent dans un processus séparé de ``tests/`` : ce dossier-là remplace les modules
``homeassistant`` par le faux HA de ``tests/ha_mock.py``, incompatible avec le vrai.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import os
import sys

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from custom_components.smart_remote_rebirth.const import DOMAIN  # noqa: E402
from tests.mock_remote import MockSmartRemoteServer  # noqa: E402

PIN = "12345678"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Autorise le chargement de l'intégration depuis ``custom_components``."""


@pytest.fixture
async def remote(socket_enabled: None) -> AsyncIterator[MockSmartRemoteServer]:
    """Faux appareil SR1A parlant le vrai protocole (SRP-6a, Pair-Verify, API chiffrée) en local.

    ``socket_enabled`` lève le blocage réseau du plugin : le serveur écoute sur 127.0.0.1 seulement.
    """
    server = MockSmartRemoteServer(pair_setup_delay=0.0)
    await server.start()
    yield server
    await server.stop()


@pytest.fixture
async def remote_new_port(remote: MockSmartRemoteServer) -> AsyncIterator[int]:
    """Second port d'écoute du même faux appareil : simule un changement d'adresse de la télécommande."""
    server = await asyncio.start_server(remote._handle_client, remote.host, 0)  # noqa: SLF001
    yield server.sockets[0].getsockname()[1]
    server.close()
    server.close_clients()  # Connexions persistantes du client : sinon wait_closed() attend leur expiration
    await server.wait_closed()


async def async_start_pairing(hass: HomeAssistant, remote: MockSmartRemoteServer) -> dict:
    """Saisit l'hôte puis lance l'appairage ; retourne le formulaire de saisie du PIN."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: remote.host, CONF_PORT: remote.port}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair_init"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair_pin"
    return result


async def async_pair_remote(hass: HomeAssistant, remote: MockSmartRemoteServer) -> ConfigEntry:
    """Appaire la télécommande par le vrai flux de configuration et attend la fin du setup."""
    result = await async_start_pairing(hass, remote)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": PIN})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    return result["result"]


async def async_set_options(hass: HomeAssistant, entry: ConfigEntry, **changes: object) -> None:
    """Modifie les options de l'entrée (ce qui la recharge) et attend la fin du rechargement."""
    hass.config_entries.async_update_entry(entry, options={**entry.options, **changes})
    await hass.async_block_till_done()


@pytest.fixture
async def loaded_entry(hass: HomeAssistant, remote: MockSmartRemoteServer) -> AsyncIterator[ConfigEntry]:
    """Télécommande appairée et intégration chargée ; déchargée en fin de test."""
    entry = await async_pair_remote(hass, remote)
    assert entry.state is config_entries.ConfigEntryState.LOADED
    yield entry
    if entry.state is config_entries.ConfigEntryState.LOADED:
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
