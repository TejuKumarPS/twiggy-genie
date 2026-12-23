"""Deterministic commerce policy engine (pure functions, zero I/O or LLM calls)."""

from app.policies.allergens import (
    ALLERGEN_ALIASES,
    SUPPORTED_ALLERGENS,
    AllergenCheckResult,
    evaluate_allergens,
    normalize_allergen,
    normalize_allergens,
)
from app.policies.budget import (
    HIGH_VALUE_THRESHOLD_PAISE,
    MAX_ITEM_QUANTITY,
    BudgetCheckResult,
    BudgetConstraintMode,
    calculate_line_total_paise,
    evaluate_budget,
    inr_to_paise,
    validate_paise,
    validate_quantity,
)
from app.policies.diet import (
    SUPPORTED_DIETS,
    SUPPORTED_VEG_TYPES,
    DietCheckResult,
    diet_allowed,
    evaluate_diet,
)
from app.policies.eligibility import DishEligibilityResult, evaluate_dish_eligibility
from app.policies.eta import (
    DEFAULT_TRAVEL_SPEED_KMPH,
    calculate_cart_eta_minutes,
    calculate_dish_eta_minutes,
    calculate_travel_minutes,
    haversine_distance_km,
)

__all__ = [
    "ALLERGEN_ALIASES",
    "DEFAULT_TRAVEL_SPEED_KMPH",
    "HIGH_VALUE_THRESHOLD_PAISE",
    "MAX_ITEM_QUANTITY",
    "SUPPORTED_ALLERGENS",
    "SUPPORTED_DIETS",
    "SUPPORTED_VEG_TYPES",
    "AllergenCheckResult",
    "BudgetCheckResult",
    "BudgetConstraintMode",
    "DietCheckResult",
    "DishEligibilityResult",
    "calculate_cart_eta_minutes",
    "calculate_dish_eta_minutes",
    "calculate_line_total_paise",
    "calculate_travel_minutes",
    "diet_allowed",
    "evaluate_allergens",
    "evaluate_budget",
    "evaluate_diet",
    "evaluate_dish_eligibility",
    "haversine_distance_km",
    "inr_to_paise",
    "normalize_allergen",
    "normalize_allergens",
    "validate_paise",
    "validate_quantity",
]
