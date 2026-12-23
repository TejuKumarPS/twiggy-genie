"""Combined deterministic dish eligibility evaluator for MCP tools and receipts."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from app.policies.allergens import ALLERGEN_DISCLAIMER, evaluate_allergens
from app.policies.budget import BudgetConstraintMode, calculate_line_total_paise, evaluate_budget
from app.policies.diet import evaluate_diet


class DishEligibilityResult(BaseModel):
    """Structured deterministic decision result aggregating all simultaneous checks."""

    model_config = ConfigDict(frozen=True)

    eligible: bool
    reason_codes: tuple[str, ...] = ()
    declared_allergen_conflicts: tuple[str, ...] = ()
    unverifiable_allergens: tuple[str, ...] = ()
    allergen_note: str = ALLERGEN_DISCLAIMER


def evaluate_dish_eligibility(
    *,
    user_diet: object,
    user_allergens: object,
    dish_veg_type: object,
    dish_jain_friendly: object,
    dish_allergens: object,
    restaurant_is_open: object,
    user_city: str | None = None,
    restaurant_city: str | None = None,
    dish_price_paise: int | None = None,
    quantity: int = 1,
    explicit_limit_paise: int | None = None,
    explicit_limit_mode: BudgetConstraintMode = "at_most",
    max_eta_minutes: int | None = None,
    eta_minutes: int | None = None,
) -> DishEligibilityResult:
    """Evaluate availability, city, diet, allergens, explicit budget, and ETA without short-circuit.

    Uses authoritative restaurant_is_open rather than wall-clock opening hours.
    Collects all simultaneous rejection reasons in deterministic order.
    """
    reasons: list[str] = []

    if not isinstance(restaurant_is_open, bool):
        reasons.append("AVAILABILITY_METADATA_INVALID")
    elif not restaurant_is_open:
        reasons.append("RESTAURANT_CLOSED")

    if (
        user_city is not None
        and restaurant_city is not None
        and (
            not isinstance(user_city, str)
            or not isinstance(restaurant_city, str)
            or not user_city.strip()
            or not restaurant_city.strip()
            or user_city.strip().casefold() != restaurant_city.strip().casefold()
        )
    ):
        reasons.append("OUTSIDE_SERVICE_CITY")

    diet_result = evaluate_diet(user_diet, dish_veg_type, dish_jain_friendly)
    if not diet_result.eligible and diet_result.reason_code is not None:
        reasons.append(diet_result.reason_code)

    allergen_result = evaluate_allergens(user_allergens, dish_allergens)
    reasons.extend(allergen_result.reason_codes)

    if explicit_limit_paise is not None and dish_price_paise is not None:
        total_paise = calculate_line_total_paise(dish_price_paise, quantity)
        budget_result = evaluate_budget(
            total_paise,
            explicit_limit_paise=explicit_limit_paise,
            explicit_limit_mode=explicit_limit_mode,
        )
        if not budget_result.within_explicit_limit:
            reasons.append("EXPLICIT_BUDGET_EXCEEDED")

    if max_eta_minutes is not None and eta_minutes is not None:
        if (
            isinstance(max_eta_minutes, bool)
            or not isinstance(max_eta_minutes, int)
            or max_eta_minutes < 0
            or isinstance(eta_minutes, bool)
            or not isinstance(eta_minutes, int)
            or eta_minutes < 0
        ):
            raise ValueError("ETA values must be non-negative integers.")
        if eta_minutes > max_eta_minutes:
            reasons.append("ETA_EXCEEDED")

    deduped_reasons = tuple(dict.fromkeys(reasons))
    return DishEligibilityResult(
        eligible=len(deduped_reasons) == 0,
        reason_codes=deduped_reasons,
        declared_allergen_conflicts=allergen_result.conflicts,
        unverifiable_allergens=allergen_result.unverifiable_allergens,
        allergen_note=allergen_result.note,
    )
