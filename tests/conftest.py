"""Fixtures communes des tests, exécutés contre un vrai Home Assistant.

Home Assistant est fourni par pytest-homeassistant-custom-component (fixture ``hass``) et la
télécommande par ``MockSmartRemoteServer``, un faux appareil qui parle le vrai protocole.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from uuid import uuid4

from homeassistant import config_entries
from homeassistant.config_entries import SOURCE_USER, ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError, ConfigEntryNotReady
import pytest

from custom_components.smart_remote_rebirth.config_flow import SmartRemoteConfigFlow, SmartRemoteOptionsFlowHandler
from custom_components.smart_remote_rebirth.const import CONF_SCREENS, DOMAIN
from tests.mock_remote import MockSmartRemoteServer

PIN = "12345678"
HA_SCREEN_ID = "s1"


def screens_option(entities: list[str], name: str = "Home Assistant", screen_id: str = HA_SCREEN_ID) -> dict[str, object]:
    """Options d'un seul écran Home Assistant avec ces entités (à passer à ``async_set_options``)."""
    return {CONF_SCREENS: [{"id": screen_id, "name": name, "entities": list(entities)}]}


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


def new_config_flow(hass: HomeAssistant, source: str = SOURCE_USER) -> SmartRemoteConfigFlow:
    """Flux de configuration instancié à la main, rattaché au vrai HA comme le ferait son gestionnaire.

    Pour les tests qui appellent directement les étapes (fuzzing, concurrence) plutôt que de passer
    par ``hass.config_entries.flow``.
    """
    flow = SmartRemoteConfigFlow()
    flow.hass = hass
    flow.handler = DOMAIN
    flow.flow_id = uuid4().hex
    flow.context = {"source": source}
    return flow


def new_options_flow(hass: HomeAssistant, entry: ConfigEntry) -> SmartRemoteOptionsFlowHandler:
    """Flux d'options instancié à la main ; l'entrée est ajoutée à HA si elle ne l'est pas encore."""
    if hass.config_entries.async_get_entry(entry.entry_id) is None:
        entry.add_to_hass(hass)
    flow = SmartRemoteOptionsFlowHandler()
    flow.hass = hass
    flow.handler = entry.entry_id
    flow.flow_id = uuid4().hex
    flow.context = {"source": "user"}
    return flow


async def setup_via_ha(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Installe l'entrée par le gestionnaire de HA et traduit son état final en résultat de setup.

    Remplace les appels directs à ``async_setup_entry`` des anciens tests : HA refuse qu'une intégration
    soit installée hors de son gestionnaire (``async_config_entry_first_refresh``, plateformes).
    SETUP_RETRY redevient ``ConfigEntryNotReady`` et un échec suivi d'un réappairage ``ConfigEntryAuthFailed``.
    """
    if hass.config_entries.async_get_entry(entry.entry_id) is None:
        entry.add_to_hass(hass)
    if entry.state is ConfigEntryState.LOADED:
        return True
    if entry.state is ConfigEntryState.SETUP_RETRY:
        await hass.config_entries.async_unload(entry.entry_id)
    result = await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    if entry.state is ConfigEntryState.SETUP_RETRY:
        raise ConfigEntryNotReady(entry.reason)
    if entry.state is ConfigEntryState.SETUP_ERROR:
        if any(
            flow["context"].get("entry_id") == entry.entry_id
            for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        ):
            raise ConfigEntryAuthFailed(entry.reason)
        raise ConfigEntryError(entry.reason)
    return result


async def unload_via_ha(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Décharge l'entrée par le gestionnaire de HA (pendant de ``setup_via_ha``)."""
    if entry.state is not ConfigEntryState.LOADED:
        return True
    result = await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    return result
