"""Validation du compilateur d'écrans personnalisés et du réordonnancement du carrousel.

Fonctions pures : aucun Home Assistant ni télécommande simulée n'est nécessaire.
"""

from __future__ import annotations

import pytest

from custom_components.smart_remote_rebirth.custom_ui import (
    build_custom_ui_payload,
    merge_carousel_order,
    resolve_component_id_from_carousel,
)

TV = "sevenhugs.control.ir:tv1"
WEBHOOK = "sevenhugs.control.webhooks:abc"


def _button(key: str, **extra: object) -> dict[str, object]:
    return {"type": "button", "key": key, **extra}


def _all_widgets(payload: dict) -> list[dict]:
    return [w for screen in payload["layout"]["fragments"][0]["screens"] for w in screen["widgets"]]


class TestResolveComponentId:
    @pytest.mark.parametrize("target", ["", "   ", None])
    def test_empty_target_is_rejected(self, target: object) -> None:
        with pytest.raises(ValueError):
            resolve_component_id_from_carousel(target, [])  # type: ignore[arg-type]

    def test_non_mapping_carousel_items_are_skipped(self) -> None:
        carousel = ["garbage", {"id": TV, "name": "Télé"}]
        assert resolve_component_id_from_carousel("télé", carousel) == TV  # type: ignore[list-item]

    def test_unknown_but_valid_id_is_accepted(self) -> None:
        assert resolve_component_id_from_carousel("pkg:dev", []) == "pkg:dev"


class TestMergeCarouselOrder:
    def test_unsupported_spec_types_and_empty_queries_are_ignored(self) -> None:
        carousel = [{"id": TV, "name": "TV"}, {"id": WEBHOOK, "name": "HA"}]
        result = merge_carousel_order(carousel, [42, {"name": "   "}, "home_assistant"])  # type: ignore[list-item]
        assert [item["id"] for item in result] == [WEBHOOK, TV]

    def test_mapping_spec_overrides_name_and_hidden(self) -> None:
        carousel = [{"id": TV, "name": "TV"}]
        result = merge_carousel_order(carousel, [{"id": TV, "name": "Salon", "hidden": True}])
        assert result == [{"id": TV, "name": "Salon", "hidden": True}]


class TestBuildPayloadErrors:
    def test_raw_layout_must_be_a_mapping(self) -> None:
        with pytest.raises(ValueError, match="raw_layout"):
            build_custom_ui_payload(TV, raw_layout=["nope"])  # type: ignore[arg-type]

    def test_full_raw_layout_gets_the_target_ids(self) -> None:
        payload = build_custom_ui_payload(
            TV, raw_layout={"package_id": "x", "layout": {"fragments": []}}
        )
        assert (payload["package_id"], payload["device_id"]) == ("sevenhugs.control.ir", "tv1")
        assert payload["customized"] is True

    def test_raw_layout_fragments_are_wrapped(self) -> None:
        payload = build_custom_ui_payload(TV, raw_layout={"fragments": []})
        assert payload["layout"] == {"fragments": []}
        assert payload["device_id"] == "tv1"

    def test_raw_layout_without_layout_or_fragments_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="layout"):
            build_custom_ui_payload(TV, raw_layout={"other": 1})

    def test_nothing_to_build_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="widgets"):
            build_custom_ui_payload(TV)

    def test_unknown_widget_type_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="inconnu"):
            build_custom_ui_payload(TV, widgets=[{"type": "slider"}])

    def test_half_coordinates_are_rejected(self) -> None:
        with pytest.raises(ValueError, match="'x' et 'y'"):
            build_custom_ui_payload(TV, widgets=[_button("ok", x=0)])

    def test_button_without_key_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="key"):
            build_custom_ui_payload(TV, widgets=[{"type": "button"}])

    def test_non_mapping_widget_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="dictionnaire"):
            build_custom_ui_payload(TV, widgets=["ok"])  # type: ignore[list-item]

    @pytest.mark.parametrize(
        ("widgets", "message"),
        [
            ([_button("ok", x=5, y=0)], "hors des limites"),
            ([_button("a", x=0, y=0), _button("b", x=0, y=0)], "Collision"),
        ],
    )
    def test_explicit_positions_are_checked(self, widgets: list, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            build_custom_ui_payload(TV, widgets=widgets)

    def test_widget_taller_than_the_grid_cannot_be_placed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from custom_components.smart_remote_rebirth import custom_ui

        monkeypatch.setitem(custom_ui.WIDGET_SPECS, "giant", {"width": 6, "height": 14, "controls": []})
        with pytest.raises(ValueError, match="Impossible de placer"):
            build_custom_ui_payload(TV, widgets=[{"type": "giant"}])


class TestBuildPayloadScreens:
    def test_screen_must_be_a_mapping(self) -> None:
        with pytest.raises(ValueError, match="#1"):
            build_custom_ui_payload(TV, screens=["page"])  # type: ignore[list-item]

    def test_screen_needs_widgets(self) -> None:
        with pytest.raises(ValueError, match="non vide"):
            build_custom_ui_payload(TV, screens=[{"widgets": []}])

    def test_screen_widget_must_be_a_mapping(self) -> None:
        with pytest.raises(ValueError, match="dictionnaire"):
            build_custom_ui_payload(TV, screens=[{"widgets": ["ok"]}])

    @pytest.mark.parametrize(
        ("widgets", "message"),
        [
            ([_button("ok", x=0, y=11)], "hors des limites"),
            ([_button("a", x=2, y=2), _button("b", x=2, y=2)], "Collision"),
            ([{"type": "numpad"}, {"type": "numpad"}], "Espace insuffisant"),
        ],
    )
    def test_screen_placement_errors(self, widgets: list, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            build_custom_ui_payload(TV, screens=[{"widgets": widgets}])

    def test_explicit_and_automatic_placement_share_a_page(self) -> None:
        payload = build_custom_ui_payload(
            TV,
            screens=[{"widgets": [_button("a", x=0, y=0), _button("b")]}],
        )
        positions = {w["id"]: (w["x"], w["y"]) for w in _all_widgets(payload)}
        assert positions == {"a_1": (0, 0), "b_2": (2, 0)}


class TestBuildPayloadContent:
    def test_command_names_come_from_both_catalogue_shapes(self) -> None:
        payload = build_custom_ui_payload(
            TV,
            widgets=[_button("power_on"), _button("mute", long_press_key="vol_down")],
            available_commands=[
                {"commands": [{"key": "power_on", "name": "Allumer"}, "garbage"]},
                {"key": "mute", "name": "Muet"},
                "garbage",
            ],
        )
        widgets = _all_widgets(payload)
        assert widgets[0]["controls"][0]["touch"]["name"] == "Allumer"
        assert widgets[1]["controls"][0]["touch"]["name"] == "Muet"
        assert widgets[1]["controls"][0]["long_press"]["key"] == "vol_down"

    def test_controls_map_remaps_block_keys(self) -> None:
        payload = build_custom_ui_payload(
            TV, widgets=[{"type": "abcd", "controls_map": {"a": "red"}}]
        )
        keys = [c["touch"]["key"] for c in _all_widgets(payload)[0]["controls"]]
        assert keys == ["red", "b", "c", "d"]

    def test_existing_top_is_kept_when_no_top_key_is_given(self) -> None:
        existing = {"layout": {"top": {"id": "keep", "type": "top"}}}
        payload = build_custom_ui_payload(
            TV, widgets=[_button("ok")], top_key=None, existing_ui=existing
        )
        assert payload["layout"]["top"] == {"id": "keep", "type": "top"}

    def test_existing_top_id_and_icon_are_reused_with_a_new_key(self) -> None:
        existing = {"layout": {"top": {"id": "top_x", "icon": "tv"}}}
        payload = build_custom_ui_payload(
            TV, widgets=[_button("ok")], top_key="input", existing_ui=existing
        )
        top = payload["layout"]["top"]
        assert (top["id"], top["icon"]) == ("top_x", "tv")
        assert top["controls"][0]["touch"]["key"] == "input"
