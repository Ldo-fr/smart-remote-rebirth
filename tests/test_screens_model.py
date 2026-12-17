"""Écrans Home Assistant des options : lecture tolérante, migration d'avant la 0.13 et ordre du carrousel.

Fonctions pures : aucun Home Assistant ni télécommande simulée n'est nécessaire.
"""

from __future__ import annotations

from custom_components.smart_remote_rebirth.const import (
    CONF_CAROUSEL_ORDER,
    CONF_ENTITIES,
    CONF_PUSHED_SCREENS,
    CONF_SCREENS,
    CONF_WEBHOOK_SCREEN_NAME,
)
from custom_components.smart_remote_rebirth.screens import (
    all_screen_entities,
    carousel_layout,
    get_pushed_screens,
    get_screens,
    migrate_legacy_options,
)

TV = "sevenhugs.control.infrared:tv"
WEBHOOK = "sevenhugs.control.webhooks:abc"


def test_invalid_screens_are_skipped_and_entities_cleaned() -> None:
    options = {
        CONF_SCREENS: [
            "garbage",
            {"id": ""},
            {"id": "a", "name": "  ", "entities": ["light.x", "light.x", "sevenhugs.control.ir:tv", "bad", 3]},
            {"id": "a", "name": "Doublon"},
            {"id": "b", "name": " Chambre ", "entities": "light.y", "hidden": True},
        ]
    }
    assert get_screens(options) == [
        {"id": "a", "name": "Home Assistant", "entities": ["light.x"], "hidden": False},
        {"id": "b", "name": "Chambre", "entities": [], "hidden": True},
    ]
    assert all_screen_entities({CONF_SCREENS: [{"id": "a", "entities": ["Light.X"]}]}) == {"light.x"}


def test_pushed_screens_ignore_unknown_devices() -> None:
    data = {CONF_PUSHED_SCREENS: {"a": "garbage", "b": {"device": "pkg:x"}, "c": {"device": WEBHOOK, "fingerprint": 3}}}
    assert get_pushed_screens(data) == {"c": {"device": WEBHOOK, "fingerprint": ""}}


def test_layout_resolves_screen_references_and_skips_the_rest() -> None:
    options = {
        CONF_SCREENS: [{"id": "a", "name": "Salon"}, {"id": "b", "name": "Chambre", "hidden": True}],
        CONF_CAROUSEL_ORDER: [None, "", TV, "home_assistant:b", "home_assistant:gone", WEBHOOK, "home_assistant:a"],
    }
    ordered, names = carousel_layout(options, {"a": WEBHOOK, "b": "sevenhugs.control.webhooks:b"})
    # Les écrans Home Assistant portent leur visibilité, réglée dans les options
    assert ordered == [
        TV, {"id": "sevenhugs.control.webhooks:b", "hidden": True}, {"id": WEBHOOK, "hidden": False}
    ]
    assert names == {WEBHOOK: "Salon", "sevenhugs.control.webhooks:b": "Chambre"}


def test_layout_without_order_puts_the_screens_first() -> None:
    options = {CONF_SCREENS: [{"id": "a", "name": "Salon"}, {"id": "b", "name": "Chambre"}]}
    assert carousel_layout(options, {"b": WEBHOOK})[0] == [{"id": WEBHOOK, "hidden": False}]
    assert carousel_layout(options, {})[0] is None
    assert carousel_layout({**options, CONF_CAROUSEL_ORDER: []}, {"b": WEBHOOK})[0] is None


def test_migration_keeps_an_unpinned_screen_in_place() -> None:
    migrated = migrate_legacy_options(
        {CONF_ENTITIES: ["light.x"], "pin_ha_first": False, CONF_CAROUSEL_ORDER: [WEBHOOK, TV]}, {}
    )
    assert migrated[CONF_CAROUSEL_ORDER] == [TV]
    assert "pin_ha_first" not in migrated


def test_migration_reads_entities_kept_in_the_entry_data() -> None:
    migrated = migrate_legacy_options({CONF_WEBHOOK_SCREEN_NAME: " "}, {CONF_ENTITIES: ["light.x"]})
    [screen] = migrated[CONF_SCREENS]
    assert (screen["name"], screen["entities"]) == ("Home Assistant", ["light.x"])


def test_migration_leaves_screens_alone_once_converted() -> None:
    screens = [{"id": "a", "name": "Salon", "entities": []}]
    migrated = migrate_legacy_options({CONF_SCREENS: screens, CONF_ENTITIES: ["light.x"]}, {})
    assert migrated == {CONF_SCREENS: screens}
