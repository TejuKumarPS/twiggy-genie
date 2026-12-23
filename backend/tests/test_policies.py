"""Comprehensive parameterized unit tests for deterministic commerce policies."""

from __future__ import annotations

import math
from typing import Any

import pytest

from app.policies import (
    ALLERGEN_ALIASES,
    DEFAULT_TRAVEL_SPEED_KMPH,
    HIGH_VALUE_THRESHOLD_PAISE,
    MAX_ITEM_QUANTITY,
    SUPPORTED_ALLERGENS,
    calculate_cart_eta_minutes,
    calculate_dish_eta_minutes,
    calculate_line_total_paise,
    calculate_travel_minutes,
    diet_allowed,
    evaluate_allergens,
    evaluate_budget,
    evaluate_diet,
    evaluate_dish_eligibility,
    haversine_distance_km,
    inr_to_paise,
    normalize_allergen,
    normalize_allergens,
    validate_paise,
    validate_quantity,
)

# ---------------------------------------------------------------------------
# Diet matrix: all 4 diets x 3 veg_types x jain_friendly (24 combos)
# ---------------------------------------------------------------------------

DIET_MATRIX: list[tuple[str, str, bool, bool, str | None]] = [
    # veg
    ("veg", "veg", False, True, None),
    ("veg", "veg", True, True, None),
    ("veg", "egg", False, False, "DIET_CONFLICT"),
    ("veg", "egg", True, False, "DIET_METADATA_INVALID"),
    ("veg", "nonveg", False, False, "DIET_CONFLICT"),
    ("veg", "nonveg", True, False, "DIET_METADATA_INVALID"),
    # jain
    ("jain", "veg", False, False, "DIET_CONFLICT"),
    ("jain", "veg", True, True, None),
    ("jain", "egg", False, False, "DIET_CONFLICT"),
    ("jain", "egg", True, False, "DIET_METADATA_INVALID"),
    ("jain", "nonveg", False, False, "DIET_CONFLICT"),
    ("jain", "nonveg", True, False, "DIET_METADATA_INVALID"),
    # eggetarian
    ("eggetarian", "veg", False, True, None),
    ("eggetarian", "veg", True, True, None),
    ("eggetarian", "egg", False, True, None),
    ("eggetarian", "egg", True, False, "DIET_METADATA_INVALID"),
    ("eggetarian", "nonveg", False, False, "DIET_CONFLICT"),
    ("eggetarian", "nonveg", True, False, "DIET_METADATA_INVALID"),
    # nonveg
    ("nonveg", "veg", False, True, None),
    ("nonveg", "veg", True, True, None),
    ("nonveg", "egg", False, True, None),
    ("nonveg", "egg", True, False, "DIET_METADATA_INVALID"),
    ("nonveg", "nonveg", False, True, None),
    ("nonveg", "nonveg", True, False, "DIET_METADATA_INVALID"),
]


@pytest.mark.parametrize("diet,veg_type,jain_friendly,expected,reason", DIET_MATRIX)
def test_diet_full_matrix(
    diet: str,
    veg_type: str,
    jain_friendly: bool,
    expected: bool,
    reason: str | None,
) -> None:
    result = evaluate_diet(diet, veg_type, jain_friendly)
    assert result.eligible is expected
    assert result.reason_code == reason
    assert diet_allowed(diet, veg_type, jain_friendly) is expected


@pytest.mark.parametrize(
    "diet,veg_type,jain_friendly,expected_reason",
    [
        ("vegan", "veg", False, "DIET_UNKNOWN"),
        ("", "veg", False, "DIET_UNKNOWN"),
        (None, "veg", False, "DIET_UNKNOWN"),
        ("veg", "fish", False, "DIET_METADATA_INVALID"),
        ("veg", None, False, "DIET_METADATA_INVALID"),
        ("veg", "veg", "true", "DIET_METADATA_INVALID"),
    ],
)
def test_diet_invalid_inputs_rejected_conservatively(
    diet: object,
    veg_type: object,
    jain_friendly: object,
    expected_reason: str,
) -> None:
    result = evaluate_diet(diet, veg_type, jain_friendly)
    assert result.eligible is False
    assert result.reason_code == expected_reason


# ---------------------------------------------------------------------------
# Allergen eligibility and alias normalization
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("tag", sorted(SUPPORTED_ALLERGENS))
def test_every_supported_allergen_blocks_match_and_allows_non_match(tag: str) -> None:
    blocked = evaluate_allergens([tag], [tag])
    assert blocked.eligible is False
    assert blocked.conflicts == (tag,)
    assert blocked.unverifiable_allergens == ()
    assert blocked.reason_codes == ("ALLERGEN_CONFLICT",)
    assert "medical safety" in blocked.note.casefold()

    empty_declared = evaluate_allergens([tag], [])
    assert empty_declared.eligible is True
    assert empty_declared.conflicts == ()
    assert empty_declared.unverifiable_allergens == ()
    assert empty_declared.reason_codes == ()


@pytest.mark.parametrize(
    "raw,canonical",
    [
        ("peanuts", "peanut"),
        ("PEANUTS", "peanut"),
        ("groundnut", "peanut"),
        ("Groundnuts", "peanut"),
        ("tree nuts", "tree_nut"),
        ("Tree-Nuts", "tree_nut"),
        ("soya", "soy"),
        ("milk", "dairy"),
        ("eggs", "egg"),
        ("Sesame", "sesame"),
        ("fish", "fish"),
    ],
)
def test_allergen_aliases_and_preservation(raw: str, canonical: str) -> None:
    assert normalize_allergen(raw) == canonical
    assert "fish" not in ALLERGEN_ALIASES  # Never equate finfish with shellfish.


def test_allergen_multiple_aliases_and_conflicts() -> None:
    normalized = normalize_allergens(["Groundnut", "Peanuts", "Milk", "Soya", "Tree Nuts", "Eggs"])
    assert normalized == ["peanut", "dairy", "soy", "tree_nut", "egg"]

    result = evaluate_allergens(["groundnut", "milk"], ["peanut", "dairy", "gluten"])
    assert result.eligible is False
    assert result.conflicts == ("dairy", "peanut")
    assert result.reason_codes == ("ALLERGEN_CONFLICT",)


def test_egg_allergen_on_nonveg_dish_blocks_independently_of_diet() -> None:
    combined = evaluate_dish_eligibility(
        user_diet="nonveg",
        user_allergens=["eggs"],
        dish_veg_type="nonveg",
        dish_jain_friendly=False,
        dish_allergens=["egg"],
        restaurant_is_open=True,
    )
    assert combined.eligible is False
    assert combined.reason_codes == ("ALLERGEN_CONFLICT",)
    assert combined.declared_allergen_conflicts == ("egg",)


def test_unknown_allergens_never_discarded_and_return_unverifiable() -> None:
    unverifiable = evaluate_allergens(["sesame", "fish"], [])
    assert unverifiable.eligible is False
    assert unverifiable.conflicts == ()
    assert unverifiable.unverifiable_allergens == ("fish", "sesame")
    assert unverifiable.reason_codes == ("UNVERIFIABLE_ALLERGEN",)

    both = evaluate_allergens(["groundnut", "sesame"], ["peanut"])
    assert both.eligible is False
    assert both.conflicts == ("peanut",)
    assert both.unverifiable_allergens == ("sesame",)
    assert both.reason_codes == ("ALLERGEN_CONFLICT", "UNVERIFIABLE_ALLERGEN")


@pytest.mark.parametrize(
    "user_allergens,dish_allergens",
    [
        (["peanut"], None),
        (["peanut"], "peanut"),
        (["peanut"], [None]),
        (["peanut"], ["   "]),
        (["peanut"], [123]),
        (None, []),
        ("peanut", []),
        ([""], []),
    ],
)
def test_malformed_allergen_metadata_rejected_conservatively(
    user_allergens: object,
    dish_allergens: object,
) -> None:
    result = evaluate_allergens(user_allergens, dish_allergens)
    assert result.eligible is False
    assert result.reason_codes == ("ALLERGEN_METADATA_INVALID",)


# ---------------------------------------------------------------------------
# Budget and approval boundaries (integer paise)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "total_paise,limit_paise,mode,expected_within",
    [
        (29999, 30000, "under", True),
        (30000, 30000, "under", False),
        (30001, 30000, "under", False),
        (29999, 30000, "at_most", True),
        (30000, 30000, "at_most", True),
        (30001, 30000, "at_most", False),
        (0, 0, "at_most", True),
        (0, 0, "under", False),
    ],
)
def test_explicit_budget_strict_and_inclusive_boundaries(
    total_paise: int,
    limit_paise: int,
    mode: str,
    expected_within: bool,
) -> None:
    res = evaluate_budget(
        total_paise,
        explicit_limit_paise=limit_paise,
        explicit_limit_mode=mode,  # type: ignore[arg-type]
    )
    assert res.within_explicit_limit is expected_within
    assert ("EXPLICIT_BUDGET_EXCEEDED" in res.reason_codes) is (not expected_within)


@pytest.mark.parametrize(
    "total_paise,expected_high_value",
    [
        (199_900, False),  # Rs 1,999.00
        (200_000, False),  # Rs 2,000.00 (exact threshold does NOT trigger)
        (200_001, True),  # Rs 2,000.01
        (200_100, True),  # Rs 2,001.00
    ],
)
def test_high_value_approval_exact_boundaries(
    total_paise: int,
    expected_high_value: bool,
) -> None:
    assert HIGH_VALUE_THRESHOLD_PAISE == 200_000
    res = evaluate_budget(total_paise, profile_budget_paise=250_000)
    assert res.high_value_approval_required is expected_high_value
    assert res.profile_budget_ack_required is False
    assert ("HIGH_VALUE_APPROVAL_REQUIRED" in res.reason_codes) is expected_high_value


def test_budget_ack_and_high_value_and_explicit_limit_are_independent() -> None:
    # Rs 1,999 exceeds Rs 500 profile budget, does NOT trigger high-value approval.
    r1 = evaluate_budget(199_900, profile_budget_paise=50_000)
    assert r1.profile_budget_ack_required is True
    assert r1.high_value_approval_required is False
    assert r1.reason_codes == ("PROFILE_BUDGET_APPROVAL_REQUIRED",)

    # Rs 2,001 within Rs 3,000 profile budget, still triggers high-value approval.
    r2 = evaluate_budget(200_100, profile_budget_paise=300_000)
    assert r2.profile_budget_ack_required is False
    assert r2.high_value_approval_required is True
    assert r2.reason_codes == ("HIGH_VALUE_APPROVAL_REQUIRED",)

    # All three conditions fire simultaneously.
    r3 = evaluate_budget(
        250_000,
        explicit_limit_paise=100_000,
        explicit_limit_mode="under",
        profile_budget_paise=150_000,
    )
    assert r3.within_explicit_limit is False
    assert r3.profile_budget_ack_required is True
    assert r3.high_value_approval_required is True
    assert r3.allowed_without_override is False
    assert r3.reason_codes == (
        "EXPLICIT_BUDGET_EXCEEDED",
        "PROFILE_BUDGET_APPROVAL_REQUIRED",
        "HIGH_VALUE_APPROVAL_REQUIRED",
    )


@pytest.mark.parametrize("bad_amount", [-1, True, False, 100.5, "100", None])
def test_invalid_monetary_values_rejected(bad_amount: Any) -> None:
    with pytest.raises(ValueError):
        validate_paise(bad_amount)
    with pytest.raises(ValueError):
        inr_to_paise(bad_amount)
    with pytest.raises(ValueError):
        evaluate_budget(bad_amount)


@pytest.mark.parametrize("bad_qty", [0, -1, MAX_ITEM_QUANTITY + 1, True, 1.5, "2", None])
def test_invalid_quantities_rejected(bad_qty: Any) -> None:
    with pytest.raises(ValueError):
        validate_quantity(bad_qty)


def test_zero_price_disallowed_for_line_total_and_exact_paise_math() -> None:
    with pytest.raises(ValueError):
        calculate_line_total_paise(0, 1)
    assert inr_to_paise(0) == 0
    assert inr_to_paise(343) == 34300
    assert calculate_line_total_paise(24950, 3) == 74850


# ---------------------------------------------------------------------------
# ETA and Haversine distance
# ---------------------------------------------------------------------------


def test_eta_identical_coordinates_and_known_distance() -> None:
    assert haversine_distance_km(12.9716, 77.5946, 12.9716, 77.5946) == 0.0
    assert calculate_travel_minutes(0.0) == 0
    assert calculate_dish_eta_minutes(15, 12.9716, 77.5946, 12.9716, 77.5946) == 15

    # 1 degree of latitude on a sphere of radius 6371 km is ~111.195 km.
    dist = haversine_distance_km(0.0, 0.0, 1.0, 0.0)
    assert math.isclose(dist, 111.1949266, rel_tol=1e-5)

    # Rounding: 25 km/h -> 1 km takes 2.4 min -> ceil = 3 min; 10 km takes 24 min -> 24.
    assert DEFAULT_TRAVEL_SPEED_KMPH == 25.0
    assert calculate_travel_minutes(1.0, 25.0) == 3
    assert calculate_travel_minutes(10.0, 25.0) == 24
    assert calculate_travel_minutes(10.1, 25.0) == 25


def test_cart_eta_uses_max_prep_time_plus_travel() -> None:
    eta = calculate_cart_eta_minutes([10, 22, 15], 12.9716, 77.5946, 12.9716, 77.5946)
    assert eta == 22

    # Non-zero distance adds identical travel minutes to single max prep.
    single_max = calculate_dish_eta_minutes(22, 12.97, 77.59, 13.00, 77.62)
    cart_eta = calculate_cart_eta_minutes([10, 22, 15], 12.97, 77.59, 13.00, 77.62)
    assert cart_eta == single_max


@pytest.mark.parametrize(
    "args",
    [
        (91.0, 0.0, 0.0, 0.0),
        (-91.0, 0.0, 0.0, 0.0),
        (0.0, 181.0, 0.0, 0.0),
        (0.0, -181.0, 0.0, 0.0),
        (float("nan"), 0.0, 0.0, 0.0),
        (float("inf"), 0.0, 0.0, 0.0),
        (True, 0.0, 0.0, 0.0),
    ],
)
def test_eta_invalid_coordinates_rejected(args: tuple[Any, Any, Any, Any]) -> None:
    with pytest.raises(ValueError):
        haversine_distance_km(*args)


@pytest.mark.parametrize("bad_speed", [0, -10, float("nan"), float("inf"), True])
def test_eta_invalid_speed_rejected(bad_speed: Any) -> None:
    with pytest.raises(ValueError):
        calculate_travel_minutes(5.0, speed_kmph=bad_speed)


def test_eta_invalid_prep_times_rejected() -> None:
    with pytest.raises(ValueError):
        calculate_cart_eta_minutes([], 12.97, 77.59, 12.97, 77.59)
    with pytest.raises(ValueError):
        calculate_dish_eta_minutes(-1, 12.97, 77.59, 12.97, 77.59)
    with pytest.raises(ValueError):
        calculate_dish_eta_minutes(True, 12.97, 77.59, 12.97, 77.59)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Combined eligibility
# ---------------------------------------------------------------------------


def test_combined_eligibility_collects_multiple_simultaneous_reasons() -> None:
    result = evaluate_dish_eligibility(
        user_diet="jain",
        user_allergens=["groundnuts", "sesame"],
        dish_veg_type="nonveg",
        dish_jain_friendly=False,
        dish_allergens=["peanut"],
        restaurant_is_open=False,
        user_city="Bengaluru",
        restaurant_city="Mumbai",
        dish_price_paise=35000,
        quantity=1,
        explicit_limit_paise=30000,
        explicit_limit_mode="under",
        max_eta_minutes=30,
        eta_minutes=35,
    )
    assert result.eligible is False
    assert result.declared_allergen_conflicts == ("peanut",)
    assert result.unverifiable_allergens == ("sesame",)
    assert result.reason_codes == (
        "RESTAURANT_CLOSED",
        "OUTSIDE_SERVICE_CITY",
        "DIET_CONFLICT",
        "ALLERGEN_CONFLICT",
        "UNVERIFIABLE_ALLERGEN",
        "EXPLICIT_BUDGET_EXCEEDED",
        "ETA_EXCEEDED",
    )


def test_combined_eligibility_passes_when_all_constraints_met() -> None:
    result = evaluate_dish_eligibility(
        user_diet="veg",
        user_allergens=["milk"],
        dish_veg_type="veg",
        dish_jain_friendly=False,
        dish_allergens=[],
        restaurant_is_open=True,
        user_city="Bengaluru",
        restaurant_city="bengaluru",
        dish_price_paise=29900,
        quantity=1,
        explicit_limit_paise=30000,
        explicit_limit_mode="under",
        max_eta_minutes=30,
        eta_minutes=30,
    )
    assert result.eligible is True
    assert result.reason_codes == ()
    assert result.declared_allergen_conflicts == ()
    assert result.unverifiable_allergens == ()


def test_combined_eligibility_rejects_non_bool_availability() -> None:
    result = evaluate_dish_eligibility(
        user_diet="veg",
        user_allergens=[],
        dish_veg_type="veg",
        dish_jain_friendly=False,
        dish_allergens=[],
        restaurant_is_open="true",
    )
    assert result.eligible is False
    assert result.reason_codes == ("AVAILABILITY_METADATA_INVALID",)
