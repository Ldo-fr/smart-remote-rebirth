"""Cohérence des traductions : chaque erreur levée a son message en anglais et en français."""

from __future__ import annotations

import json
from pathlib import Path
import re
import string

import pytest

COMPONENT = Path(__file__).parent.parent / "custom_components" / "smart_remote_rebirth"
LANGUAGES = ("strings.json", "translations/en.json", "translations/fr.json")


def _load(name: str) -> dict:
    return json.loads((COMPONENT / name).read_text(encoding="utf-8"))


def _raised_translation_keys() -> dict[str, set[str]]:
    """Clés de traduction levées dans le code, avec les placeholders fournis."""
    keys: dict[str, set[str]] = {}
    for source in COMPONENT.glob("*.py"):
        text = source.read_text(encoding="utf-8")
        for match in re.finditer(r'translation_key="(\w+)"(?:,\s*translation_placeholders=\{([^}]*)\})?', text):
            keys[match.group(1)] = set(re.findall(r'"(\w+)":', match.group(2) or ""))
    return keys


def test_code_raises_translated_errors() -> None:
    assert len(_raised_translation_keys()) >= 14


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_raised_error_is_translated_with_its_placeholders(language: str) -> None:
    exceptions = _load(language)["exceptions"]
    selectors = _load(language)["selector"]
    for key, placeholders in _raised_translation_keys().items():
        if key in selectors:  # libellés d'un sélecteur de formulaire, pas une erreur
            continue
        assert key in exceptions, f"{language} : message manquant pour {key}"
        message = exceptions[key]["message"]
        used = {name for _, name, _, _ in string.Formatter().parse(message) if name}
        assert used == placeholders, f"{language} : placeholders de {key} : {used} au lieu de {placeholders}"


@pytest.mark.parametrize("language", LANGUAGES[1:])
def test_translations_have_the_same_keys_as_strings(language: str) -> None:
    def flatten(data: dict, prefix: str = "") -> set[str]:
        keys: set[str] = set()
        for key, value in data.items():
            path = f"{prefix}{key}"
            keys |= flatten(value, f"{path}.") if isinstance(value, dict) else {path}
        return keys

    assert flatten(_load(language)) == flatten(_load("strings.json"))


def test_every_button_has_an_icon_and_no_icon_is_set_in_code() -> None:
    icons = _load("icons.json")["entity"]
    assert set(icons["button"]) == set(_load("strings.json")["entity"]["button"])
    assert all(value["default"].startswith("mdi:") for value in icons["button"].values())
    for module in COMPONENT.glob("*.py"):
        assert "_attr_icon" not in module.read_text(encoding="utf-8"), module.name
