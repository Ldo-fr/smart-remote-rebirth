"""Ordonnancement non destructif du carrousel de la télécommande (`carousel_order`)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import copy
from typing import Any


def merge_carousel_order(
    current_carousel: Sequence[Mapping[str, Any]],
    ordered_items: Sequence[str | Mapping[str, Any]] | None = None,
    *,
    webhook_screen_name: str | None = None,
    pin_ha_first: bool = False,
) -> list[dict[str, Any]]:
    """Réordonne et met à jour `carousel_order` de manière non-destructive.

    - Applique optionnellement le renommage de l'écran `sevenhugs.control.webhooks:*`
      et son épinglage en 1ère position (`pin_ha_first=True`).
    - Réordonne les écrans cités dans `ordered_items` (par ID, alias 'home_assistant'/'webhooks'
      ou nom insensible à la casse) et conserve tous les écrans non cités à la suite.
    """
    working: list[dict[str, Any]] = [
        copy.deepcopy(dict(item))
        for item in current_carousel
        if isinstance(item, Mapping) and item.get("id")
    ]

    # 1. Renommage éventuel de l'écran Webhooks Home Assistant
    if isinstance(webhook_screen_name, str) and webhook_screen_name.strip():
        clean_wh_name = webhook_screen_name.strip()
        for item in working:
            if str(item.get("id", "")).startswith("sevenhugs.control.webhooks:"):
                item["name"] = clean_wh_name

    # 2. Réordonnancement explicite selon ordered_items si fourni
    if ordered_items:
        placed_indices: set[int] = set()
        reordered: list[dict[str, Any]] = []

        for spec in ordered_items:
            if isinstance(spec, str):
                query = spec.strip()
                override_name: str | None = None
                override_hidden: bool | None = None
            elif isinstance(spec, Mapping):
                query = str(spec.get("id") or spec.get("name") or "").strip()
                raw_name = spec.get("name")
                override_name = (
                    str(raw_name).strip()
                    if isinstance(raw_name, str) and raw_name.strip() and "id" in spec
                    else None
                )
                raw_hidden = spec.get("hidden")
                override_hidden = bool(raw_hidden) if isinstance(raw_hidden, bool) else None
            else:
                continue

            if not query:
                continue

            q_lower = query.lower()
            is_webhook_alias = q_lower in (
                "webhooks",
                "home assistant",
                "home_assistant",
                "sevenhugs.control.webhooks",
            )

            matched_idx: int | None = None
            for idx, candidate in enumerate(working):
                if idx in placed_indices:
                    continue
                cid = str(candidate.get("id") or "")
                cname = str(candidate.get("name") or "")
                if (
                    cid == query
                    or cid.lower() == q_lower
                    or cname.lower() == q_lower
                    or (is_webhook_alias and cid.startswith("sevenhugs.control.webhooks:"))
                ):
                    matched_idx = idx
                    break

            if matched_idx is not None:
                placed_indices.add(matched_idx)
                target_item = working[matched_idx]
                if override_name is not None:
                    target_item["name"] = override_name
                if override_hidden is not None:
                    target_item["hidden"] = override_hidden
                reordered.append(target_item)

        # Ajout des éléments non cités à la suite pour ne perdre aucun écran
        for idx, candidate in enumerate(working):
            if idx not in placed_indices:
                reordered.append(candidate)

        working = reordered

    # 3. Épinglage en 1ère position de l'écran Webhooks Home Assistant si demandé
    if pin_ha_first:
        wh_items = [
            item
            for item in working
            if str(item.get("id", "")).startswith("sevenhugs.control.webhooks:")
        ]
        other_items = [
            item
            for item in working
            if not str(item.get("id", "")).startswith("sevenhugs.control.webhooks:")
        ]
        if wh_items:
            working = wh_items + other_items

    return working
