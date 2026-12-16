"""Fixtures communes des tests exécutés contre un vrai Home Assistant.

Ces tests tournent dans un processus séparé de ``tests/`` : ce dossier-là remplace les modules
``homeassistant`` par le faux HA de ``tests/ha_mock.py``, incompatible avec le vrai.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
import os
import sys

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tests.mock_remote import MockSmartRemoteServer  # noqa: E402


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
