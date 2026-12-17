"""Carrousel : fusion de l'ordre, écran Home Assistant épinglé, réordonnancement, renommage et masquage d'un écran."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from cryptography.hazmat.primitives.asymmetric import ed25519
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.core_config import async_process_ha_core_config
from homeassistant.data_entry_flow import FlowResult, FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.smart_remote_rebirth import (
    DOMAIN,
)
from custom_components.smart_remote_rebirth.carousel import merge_carousel_order
from custom_components.smart_remote_rebirth.client import SmartRemoteConnectionError
from custom_components.smart_remote_rebirth.const import (
    CONF_AUTO_SYNC_WEBHOOKS,
    CONF_CAROUSEL_ORDER,
    CONF_CLIENT_PRIVATE_KEY,
    CONF_CLIENT_PUBLIC_KEY,
    CONF_CONTROLLER_ID,
    CONF_ENTITIES,
    CONF_HOST,
    CONF_PORT,
    CONF_REMOTE_ID,
    CONF_REMOTE_PUBLIC_KEY,
    CONF_SERIAL_NUMBER,
)
from tests.conftest import new_options_flow, setup_via_ha, unload_via_ha
from tests.mock_remote import MockSmartRemoteServer
from tests.unittest_compat import UnittestAssertions


class TestMergeCarouselOrder(UnittestAssertions):
    """Tests unitaires de carousel.py."""

    @pytest.fixture(autouse=True)
    async def _ha_setup(self, hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[None]:
        """Vrai Home Assistant de pytest-homeassistant-custom-component (remplace asyncSetUp)."""
        self.hass = hass
        await async_process_ha_core_config(hass, {"internal_url": "http://127.0.0.1:8123"})
        yield

    def test_merge_carousel_order_non_destructive_and_pin_ha_first(self) -> None:
        """Vérifie la fusion non-destructive, le renommage et l'épinglage en tête du carrousel."""
        current = [
            {"id": "sevenhugs.control.hue:spot1", "name": "Spot 1", "hidden": False},
            {"id": "sevenhugs.control.infrared:tv1", "name": "Panasonic TV", "hidden": False},
            {"id": "sevenhugs.control.infrared:bose1", "name": "Bose SOLO5", "hidden": False},
            {"id": "sevenhugs.control.webhooks:1", "name": "Webhooks", "hidden": False},
        ]

        # 1. Renommage + épinglage automatique de l'écran Home Assistant en 1ère position
        pinned = merge_carousel_order(
            current,
            webhook_screen_name="Home Assistant",
            pin_ha_first=True,
        )
        self.assertEqual(pinned[0]["id"], "sevenhugs.control.webhooks:1")
        self.assertEqual(pinned[0]["name"], "Home Assistant")
        self.assertEqual(len(pinned), 4)

        # 2. Réordonnancement partiel avec surcharge de nom et visibilité
        reordered = merge_carousel_order(
            current,
            ordered_items=[
                {"id": "Bose SOLO5", "name": "Barre Bose", "hidden": True},
                "home_assistant",
            ],
            webhook_screen_name="Maison HA",
            pin_ha_first=False,
        )
        self.assertEqual(
            [item["id"] for item in reordered],
            [
                "sevenhugs.control.infrared:bose1",
                "sevenhugs.control.webhooks:1",
                "sevenhugs.control.hue:spot1",
                "sevenhugs.control.infrared:tv1",
            ],
        )
        self.assertEqual(reordered[0]["name"], "Barre Bose")
        self.assertTrue(reordered[0]["hidden"])
        self.assertEqual(reordered[1]["name"], "Maison HA")

class TestMergeCarouselOrderEdgeCases:
    def test_unsupported_spec_types_and_empty_queries_are_ignored(self) -> None:
        tv, webhook = "sevenhugs.control.ir:tv1", "sevenhugs.control.webhooks:abc"
        carousel = [{"id": tv, "name": "TV"}, {"id": webhook, "name": "HA"}]
        result = merge_carousel_order(carousel, [42, {"name": "   "}, "home_assistant"])  # type: ignore[list-item]
        assert [item["id"] for item in result] == [webhook, tv]

    def test_mapping_spec_overrides_name_and_hidden(self) -> None:
        tv = "sevenhugs.control.ir:tv1"
        result = merge_carousel_order([{"id": tv, "name": "TV"}], [{"id": tv, "name": "Salon", "hidden": True}])
        assert result == [{"id": tv, "name": "Salon", "hidden": True}]


class TestJalonV06EndToEndIntegration(UnittestAssertions):
    """Tests d'intégration E2E du Jalon v0.6 avec MockSmartRemoteServer et Home Assistant."""

    @pytest.fixture(autouse=True)
    async def _ha_setup(self, hass: HomeAssistant, socket_enabled: None) -> AsyncIterator[None]:
        """Vrai Home Assistant de pytest-homeassistant-custom-component (remplace asyncSetUp)."""
        self.hass = hass
        await async_process_ha_core_config(hass, {"internal_url": "http://127.0.0.1:8123"})
        self.server = MockSmartRemoteServer(pair_setup_delay=0.01)
        await self.server.start()

        client_sk = ed25519.Ed25519PrivateKey.generate()
        self.entry = MockConfigEntry(
            entry_id="entry_v06_e2e",
            domain=DOMAIN,
            title="Smart Remote (5726)",
            data={
                CONF_HOST: self.server.host,
                CONF_PORT: self.server.port,
                CONF_SERIAL_NUMBER: "a06fe048b48b260139",
                CONF_REMOTE_ID: "5726",
                CONF_CONTROLLER_ID: "ctrl-v06-e2e",
                CONF_CLIENT_PRIVATE_KEY: client_sk.private_bytes_raw().hex(),
                CONF_CLIENT_PUBLIC_KEY: client_sk.public_key().public_bytes_raw().hex(),
                CONF_REMOTE_PUBLIC_KEY: self.server.remote_pk.hex(),
            },
            options={
                CONF_ENTITIES: ["light.salon"],
                CONF_AUTO_SYNC_WEBHOOKS: True,
            },
            unique_id="a06fe048b48b260139",
        )
        self.hass.states.async_set("light.salon", "off", {"friendly_name": "Lumière Salon"})
        self.entry.add_to_hass(self.hass)
        yield
        await self.server.stop()



    async def test_post_lua_sync_pins_and_renames_home_assistant_screen(self) -> None:
        """Vérifie qu'après la synchronisation Lua, l'écran Webhooks est renommé 'Home Assistant' et placé 1er."""
        setup_ok = await setup_via_ha(self.hass, self.entry)
        self.assertTrue(setup_ok)

        # Attendre la fin de la tâche de synchronisation Lua en arrière-plan
        sync_task = self.entry.runtime_data.sync_task
        if sync_task is not None:
            await sync_task

        self.assertGreaterEqual(len(self.server.carousel_order), 3)
        first_screen = self.server.carousel_order[0]
        self.assertEqual(first_screen["id"], "sevenhugs.control.webhooks:1")
        self.assertEqual(first_screen["name"], "Home Assistant")

        await unload_via_ha(self.hass, self.entry)


    async def test_options_flow_records_reordered_carousel_devices(self) -> None:
        """Vérifie que le réordonnancement des pastilles 📟 dans l'Options Flow enregistre CONF_CAROUSEL_ORDER."""
        await setup_via_ha(self.hass, self.entry)
        sync_task = self.entry.runtime_data.sync_task
        if sync_task is not None:
            await sync_task

        flow = new_options_flow(self.hass, self.entry)
        flow.hass = self.hass

        # Affichage initial du formulaire (ordre actuel : Panasonic TV puis Bose SOLO5)
        await flow.async_step_init(None)

        # Soumission avec Bose SOLO5 placé AVANT Panasonic TV
        res = await flow.async_step_init({
            CONF_ENTITIES: [
                "sevenhugs.control.infrared:SOLO5_M3708_fff1980f",
                "sevenhugs.control.infrared:osm_T3825_31572c5c",
                "light.salon",
            ],
        })
        self.assertEqual(
            res["data"][CONF_CAROUSEL_ORDER],
            [
                "sevenhugs.control.infrared:SOLO5_M3708_fff1980f",
                "sevenhugs.control.infrared:osm_T3825_31572c5c",
            ],
        )
        self.assertEqual(res["data"][CONF_ENTITIES], ["light.salon"])

        await unload_via_ha(self.hass, self.entry)


# ============================================================================
# Renommer ou masquer un écran (⚙️ Configurer)
# ============================================================================

BOSE = "sevenhugs.control.infrared:SOLO5_M3708_fff1980f"


async def _open_screen_editor(hass: HomeAssistant, entry: ConfigEntry, screen_id: str) -> FlowResult:
    """Ouvre ⚙️ Configurer, choisit « Renommer ou masquer un écran » puis l'écran donné."""
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    assert menu["type"] is FlowResultType.MENU
    assert menu["menu_options"] == ["carousel", "screen"]
    choose = await hass.config_entries.options.async_configure(menu["flow_id"], {"next_step_id": "screen"})
    assert choose["type"] is FlowResultType.FORM
    assert choose["step_id"] == "screen"
    return await hass.config_entries.options.async_configure(choose["flow_id"], {"screen": screen_id})


async def test_screen_list_leaves_out_the_home_assistant_screen(
    hass: HomeAssistant, loaded_entry: ConfigEntry
) -> None:
    """Le titre de l'écran Home Assistant se règle dans le carrousel : il n'est pas proposé ici."""
    menu = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    choose = await hass.config_entries.options.async_configure(menu["flow_id"], {"next_step_id": "screen"})

    options = choose["data_schema"].schema["screen"].config["options"]
    values = [option["value"] for option in options]
    assert BOSE in values
    assert not any(value.startswith("sevenhugs.control.webhooks:") for value in values)
    await hass.config_entries.options.async_configure(choose["flow_id"], {"screen": BOSE})


async def test_rename_and_hide_a_screen(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer
) -> None:
    """Le nom et la visibilité sont écrits sur la télécommande ; les options restent inchangées."""
    options_before = dict(loaded_entry.options)
    form = await _open_screen_editor(hass, loaded_entry, BOSE)
    assert form["step_id"] == "screen_edit"
    assert form["description_placeholders"] == {"screen_name": "Bose SOLO5"}

    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {"name": "Barre de son", "hidden": True}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert dict(loaded_entry.options) == options_before
    bose = next(item for item in remote.carousel_order if item["id"] == BOSE)
    assert bose["name"] == "Barre de son"
    assert bose["hidden"] is True


async def test_unchanged_screen_sends_nothing(
    hass: HomeAssistant, loaded_entry: ConfigEntry, remote: MockSmartRemoteServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Valider sans rien changer ne contacte pas la télécommande (qui peut dormir)."""
    form = await _open_screen_editor(hass, loaded_entry, BOSE)
    calls: list[Any] = []

    async def record(*args: Any, **kwargs: Any) -> None:
        calls.append(args)

    monkeypatch.setattr(loaded_entry.runtime_data.client, "async_update_carousel_order", record)
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {"name": "  ", "hidden": False}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert calls == []


async def test_sleeping_remote_shows_an_error_and_keeps_the_form(
    hass: HomeAssistant, loaded_entry: ConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Télécommande endormie : message d'erreur, le formulaire reste ouvert pour réessayer."""
    form = await _open_screen_editor(hass, loaded_entry, BOSE)

    async def asleep(*args: Any, **kwargs: Any) -> None:
        raise SmartRemoteConnectionError("asleep")

    monkeypatch.setattr(loaded_entry.runtime_data.client, "async_update_carousel_order", asleep)
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {"name": "Barre de son", "hidden": False}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "screen_edit"
    assert result["errors"] == {"base": "cannot_connect"}
    await hass.config_entries.options.async_configure(form["flow_id"], {"name": "Bose SOLO5", "hidden": False})


async def test_no_screen_to_rename_aborts(hass: HomeAssistant, loaded_entry: ConfigEntry) -> None:
    """Carrousel encore inconnu (télécommande jamais lue) : le flux s'arrête avec une explication."""
    loaded_entry.runtime_data.coordinator.data = {}
    menu = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    result = await hass.config_entries.options.async_configure(menu["flow_id"], {"next_step_id": "screen"})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_screens"
