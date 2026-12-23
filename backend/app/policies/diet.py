"""Deterministic dietary eligibility rules using structured metadata only."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

SUPPORTED_DIETS: frozenset[str] = frozenset({"veg", "jain", "eggetarian", "nonveg"})
SUPPORTED_VEG_TYPES: frozenset[str] = frozenset({"veg", "egg", "nonveg"})


class DietCheckResult(BaseModel):
    """Structured result of evaluating a dish against a user's diet."""

    model_config = ConfigDict(frozen=True)

    eligible: bool
    reason_code: str | None = None


def evaluate_diet(diet: object, veg_type: object, jain_friendly: object) -> DietCheckResult:
    """Evaluate dietary compatibility strictly from structured metadata.

    Never infers diet from dish names. Unknown or malformed dietary inputs are
    rejected conservatively.
    """
    if not isinstance(diet, str):
        return DietCheckResult(eligible=False, reason_code="DIET_UNKNOWN")
    normalized_diet = diet.strip().casefold()
    if normalized_diet not in SUPPORTED_DIETS:
        return DietCheckResult(eligible=False, reason_code="DIET_UNKNOWN")

    if not isinstance(veg_type, str) or not isinstance(jain_friendly, bool):
        return DietCheckResult(eligible=False, reason_code="DIET_METADATA_INVALID")
    normalized_veg_type = veg_type.strip().casefold()
    if normalized_veg_type not in SUPPORTED_VEG_TYPES:
        return DietCheckResult(eligible=False, reason_code="DIET_METADATA_INVALID")
    if normalized_veg_type != "veg" and jain_friendly:
        return DietCheckResult(eligible=False, reason_code="DIET_METADATA_INVALID")

    if normalized_diet == "veg":
        allowed = normalized_veg_type == "veg"
    elif normalized_diet == "jain":
        allowed = normalized_veg_type == "veg" and jain_friendly
    elif normalized_diet == "eggetarian":
        allowed = normalized_veg_type in {"veg", "egg"}
    else:
        allowed = normalized_veg_type in SUPPORTED_VEG_TYPES

    if allowed:
        return DietCheckResult(eligible=True)
    return DietCheckResult(eligible=False, reason_code="DIET_CONFLICT")


def diet_allowed(diet: object, veg_type: object, jain_friendly: object) -> bool:
    """Boolean convenience wrapper around evaluate_diet()."""
    return evaluate_diet(diet, veg_type, jain_friendly).eligible
