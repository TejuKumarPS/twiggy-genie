"""Shared allergen normalization and conservative allergen eligibility checks."""

from __future__ import annotations

import re
from collections.abc import Iterable

from pydantic import BaseModel, ConfigDict

SUPPORTED_ALLERGENS: frozenset[str] = frozenset(
    {"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"}
)

ALLERGEN_ALIASES: dict[str, str] = {
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "tree_nuts": "tree_nut",
    "eggs": "egg",
    "soya": "soy",
    "milk": "dairy",
}

ALLERGEN_DISCLAIMER = (
    "Evaluated against declared catalogue allergens only; "
    "cross-contamination and medical safety are not guaranteed."
)


class AllergenCheckResult(BaseModel):
    """Structured result of checking user allergens against declared dish allergens."""

    model_config = ConfigDict(frozen=True)

    eligible: bool
    conflicts: tuple[str, ...] = ()
    unverifiable_allergens: tuple[str, ...] = ()
    reason_codes: tuple[str, ...] = ()
    note: str = ALLERGEN_DISCLAIMER


def normalize_allergen(raw_value: str) -> str:
    """Normalize whitespace/casing/hyphens and apply documented allergen aliases."""
    normalized = re.sub(r"[\s-]+", "_", raw_value.strip().casefold())
    return ALLERGEN_ALIASES.get(normalized, normalized)


def normalize_allergens(raw_values: Iterable[str]) -> list[str]:
    """Normalize, preserve unknown tags, and deduplicate allergens in first-seen order."""
    result: list[str] = []
    seen: set[str] = set()
    for item in raw_values:
        if not isinstance(item, str):
            raise ValueError("Allergen entries must be non-blank strings.")
        tag = normalize_allergen(item)
        if not tag:
            raise ValueError("Allergen entries must be non-blank strings.")
        if tag not in seen:
            seen.add(tag)
            result.append(tag)
    return result


def _parse_allergen_collection(raw_values: object) -> list[str] | None:
    if not isinstance(raw_values, (list, tuple, set, frozenset)):
        return None
    try:
        return normalize_allergens(raw_values)
    except ValueError:
        return None


def evaluate_allergens(
    user_allergens: object,
    declared_dish_allergens: object,
) -> AllergenCheckResult:
    """Evaluate declared allergen compatibility independently of diet.

    Empty declared allergen lists are valid catalogue data. Missing or malformed
    metadata is rejected conservatively. Unknown user allergens are never
    silently discarded and return UNVERIFIABLE_ALLERGEN because catalogue
    coverage is insufficient.
    """
    parsed_user = _parse_allergen_collection(user_allergens)
    parsed_dish = _parse_allergen_collection(declared_dish_allergens)

    if parsed_user is None or parsed_dish is None:
        return AllergenCheckResult(
            eligible=False,
            reason_codes=("ALLERGEN_METADATA_INVALID",),
        )

    user_set = set(parsed_user)
    dish_set = set(parsed_dish)

    conflicts = tuple(sorted(user_set & dish_set))
    unverifiable = tuple(sorted(user_set - SUPPORTED_ALLERGENS))

    reasons: list[str] = []
    if conflicts:
        reasons.append("ALLERGEN_CONFLICT")
    if unverifiable:
        reasons.append("UNVERIFIABLE_ALLERGEN")

    return AllergenCheckResult(
        eligible=not reasons,
        conflicts=conflicts,
        unverifiable_allergens=unverifiable,
        reason_codes=tuple(reasons),
    )
