"""Diagnostics téléchargeables depuis l'interface de Home Assistant."""

from __future__ import annotations

import json

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.components.diagnostics import get_diagnostics_for_config_entry
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.smart_remote_rebirth.const import (
    CONF_CLIENT_PRIVATE_KEY,
    CONF_HOST,
    CONF_REMOTE_PUBLIC_KEY,
    CONF_SERIAL_NUMBER,
    CONF_WEBHOOK_ID,
)
from tests.mock_remote import MockSmartRemoteServer


async def test_diagnostics_redact_secrets_and_summarize_state(
    hass: HomeAssistant,
    loaded_entry: ConfigEntry,
    remote: MockSmartRemoteServer,
    hass_client: ClientSessionGenerator,
) -> None:
    diagnostics = await get_diagnostics_for_config_entry(hass, hass_client, loaded_entry)

    for key in (CONF_CLIENT_PRIVATE_KEY, CONF_REMOTE_PUBLIC_KEY, CONF_HOST, CONF_SERIAL_NUMBER, CONF_WEBHOOK_ID):
        assert diagnostics["entry"]["data"][key] == "**REDACTED**", key

    # Aucun secret ne doit fuiter, où qu'il soit dans le document
    dumped = json.dumps(diagnostics)
    for secret in (
        loaded_entry.data[CONF_CLIENT_PRIVATE_KEY],
        loaded_entry.data[CONF_WEBHOOK_ID],
        remote.serial_number,
        "38:D7:CA:00:16:5E",
    ):
        assert secret not in dumped

    assert diagnostics["coordinator"]["is_connected"] is True
    assert diagnostics["coordinator"]["consecutive_failures"] == 0
    assert [item["name"] for item in diagnostics["coordinator"]["carousel_order"]] == ["Panasonic TV", "Bose SOLO5"]
    assert diagnostics["client"]["is_verified"] is True
