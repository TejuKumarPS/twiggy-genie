"""Integer-paise budget, quantity, and approval-condition policies."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

HIGH_VALUE_THRESHOLD_PAISE = 200_000  # Strictly above Rs 2,000.00 requires extra approval.
MAX_ITEM_QUANTITY = 100

BudgetConstraintMode = Literal["under", "at_most"]


class BudgetCheckResult(BaseModel):
    """Structured budget and approval conditions evaluated strictly in integer paise."""

    model_config = ConfigDict(frozen=True)

    total_paise: int
    explicit_limit_paise: int | None = None
    explicit_limit_mode: BudgetConstraintMode | None = None
    profile_budget_paise: int | None = None
    within_explicit_limit: bool
    within_profile_budget: bool
    profile_budget_ack_required: bool
    high_value_approval_required: bool
    allowed_without_override: bool
    reason_codes: tuple[str, ...] = ()


def _is_strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_paise(
    amount_paise: object,
    *,
    field_name: str = "amount_paise",
    allow_zero: bool = True,
) -> int:
    """Validate an integer paise monetary value (rejects bool, float, str, None)."""
    if not _is_strict_int(amount_paise):
        raise ValueError(f"{field_name} must be an integer number of paise.")
    assert isinstance(amount_paise, int)
    if allow_zero and amount_paise < 0:
        raise ValueError(f"{field_name} must be non-negative.")
    if not allow_zero and amount_paise <= 0:
        raise ValueError(f"{field_name} must be positive.")
    return amount_paise


def inr_to_paise(amount_inr: object, *, allow_zero: bool = True) -> int:
    """Convert an integer INR rupee amount to exact integer paise."""
    if not _is_strict_int(amount_inr):
        raise ValueError("amount_inr must be an integer number of rupees.")
    assert isinstance(amount_inr, int)
    if allow_zero and amount_inr < 0:
        raise ValueError("amount_inr must be non-negative.")
    if not allow_zero and amount_inr <= 0:
        raise ValueError("amount_inr must be positive.")
    return amount_inr * 100


def validate_quantity(
    quantity: object,
    *,
    max_quantity: int = MAX_ITEM_QUANTITY,
) -> int:
    """Validate an item quantity strictly as an integer in 1..max_quantity."""
    if not _is_strict_int(max_quantity) or max_quantity < 1:
        raise ValueError("max_quantity must be a positive integer.")
    if not _is_strict_int(quantity):
        raise ValueError("quantity must be an integer.")
    assert isinstance(quantity, int)
    if quantity < 1 or quantity > max_quantity:
        raise ValueError(f"quantity must be between 1 and {max_quantity}.")
    return quantity


def calculate_line_total_paise(
    unit_price_paise: object,
    quantity: object,
    *,
    max_quantity: int = MAX_ITEM_QUANTITY,
) -> int:
    """Compute exact integer-paise line subtotal without floating-point math."""
    price = validate_paise(unit_price_paise, field_name="unit_price_paise", allow_zero=False)
    qty = validate_quantity(quantity, max_quantity=max_quantity)
    return price * qty


def evaluate_budget(
    total_paise: object,
    *,
    explicit_limit_paise: object = None,
    explicit_limit_mode: BudgetConstraintMode = "at_most",
    profile_budget_paise: object = None,
) -> BudgetCheckResult:
    """Evaluate explicit limits, saved profile budget, and high-value approval independently.

    - Explicit "under" limits are strict (<).
    - Explicit "at_most" limits are inclusive (<=).
    - Saved profile budget exceedance requires separate acknowledgement.
    - High-value second approval applies strictly above 200000 paise (Rs 2,000.00).
    """
    validated_total = validate_paise(total_paise, field_name="total_paise", allow_zero=True)
    if explicit_limit_mode not in ("under", "at_most"):
        raise ValueError("explicit_limit_mode must be 'under' or 'at_most'.")

    validated_explicit: int | None = None
    within_explicit = True
    if explicit_limit_paise is not None:
        validated_explicit = validate_paise(
            explicit_limit_paise,
            field_name="explicit_limit_paise",
            allow_zero=True,
        )
        if explicit_limit_mode == "under":
            within_explicit = validated_total < validated_explicit
        else:
            within_explicit = validated_total <= validated_explicit

    validated_profile: int | None = None
    within_profile = True
    profile_ack_required = False
    if profile_budget_paise is not None:
        validated_profile = validate_paise(
            profile_budget_paise,
            field_name="profile_budget_paise",
            allow_zero=True,
        )
        within_profile = validated_total <= validated_profile
        profile_ack_required = not within_profile

    high_value_required = validated_total > HIGH_VALUE_THRESHOLD_PAISE

    reasons: list[str] = []
    if not within_explicit:
        reasons.append("EXPLICIT_BUDGET_EXCEEDED")
    if profile_ack_required:
        reasons.append("PROFILE_BUDGET_APPROVAL_REQUIRED")
    if high_value_required:
        reasons.append("HIGH_VALUE_APPROVAL_REQUIRED")

    return BudgetCheckResult(
        total_paise=validated_total,
        explicit_limit_paise=validated_explicit,
        explicit_limit_mode=explicit_limit_mode if validated_explicit is not None else None,
        profile_budget_paise=validated_profile,
        within_explicit_limit=within_explicit,
        within_profile_budget=within_profile,
        profile_budget_ack_required=profile_ack_required,
        high_value_approval_required=high_value_required,
        allowed_without_override=(
            within_explicit and not profile_ack_required and not high_value_required
        ),
        reason_codes=tuple(reasons),
    )
