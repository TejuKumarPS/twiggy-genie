"""Unit tests for checkout helpers, snapshot validation, ack derivation, and expiry."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from app.commerce.models import ORDER_STATUSES, Confirmation, Order
from app.commerce.schemas import (
    PlaceOrderRequest,
    PreviewOrderRequest,
    ReplaceCartItemRequest,
    UpdateCartItemRequest,
)
from app.commerce.services import (
    AcknowledgementRequiredError,
    ConfirmationStaleError,
    build_acknowledged_flags,
    derive_required_acknowledgements,
    find_missing_acknowledgements,
    is_confirmation_expired,
    validate_items_snapshot,
)
from app.db import Base
from app.policies import evaluate_budget


def test_confirmation_and_order_tables_registered() -> None:
    assert {"confirmations", "orders"} <= set(Base.metadata.tables.keys())
    assert Confirmation.__table__.primary_key.columns.keys() == ["id"]
    assert Order.__table__.primary_key.columns.keys() == ["id"]
    assert set(ORDER_STATUSES) == {
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
        "CANCELLED",
    }


def test_derive_and_check_acknowledgements() -> None:
    normal = evaluate_budget(50_000, profile_budget_paise=100_000)
    assert derive_required_acknowledgements(normal) == []

    budget_only = evaluate_budget(150_000, profile_budget_paise=100_000)
    assert derive_required_acknowledgements(budget_only) == ["budget_exceeded"]

    high_only = evaluate_budget(200_100, profile_budget_paise=300_000)
    assert derive_required_acknowledgements(high_only) == ["high_value"]

    both = evaluate_budget(250_000, profile_budget_paise=100_000)
    req = derive_required_acknowledgements(both)
    assert req == ["budget_exceeded", "high_value"]

    ack_budget = build_acknowledged_flags(
        acknowledge_budget_exceeded=True,
        acknowledge_high_value=False,
    )
    assert find_missing_acknowledgements(req, ack_budget) == ["high_value"]

    err = AcknowledgementRequiredError(["budget_exceeded", "high_value"])
    assert err.code == "HIGH_VALUE_APPROVAL_REQUIRED"
    assert err.http_status == 409
    assert err.details["reason_codes"] == [
        "PROFILE_BUDGET_APPROVAL_REQUIRED",
        "HIGH_VALUE_APPROVAL_REQUIRED",
    ]


def test_confirmation_expiry_boundary() -> None:
    now = datetime.now(UTC)
    assert is_confirmation_expired(now - timedelta(seconds=1), now) is True
    assert is_confirmation_expired(now, now) is True
    assert is_confirmation_expired(now + timedelta(seconds=1), now) is False


def test_validate_items_snapshot_accepts_valid_and_rejects_tampered() -> None:
    valid = [
        {
            "dish_id": "D0001",
            "name": "Dosa",
            "quantity": 2,
            "unit_price_paise": 15000,
            "line_total_paise": 30000,
        }
    ]
    assert validate_items_snapshot(valid) == valid

    bad_snapshots: list[Any] = [
        [],
        "not-a-list",
        [
            {
                "dish_id": "D0001",
                "name": "Dosa",
                "quantity": 2,
                "unit_price_paise": 15000,
                "line_total_paise": 99999,
            }
        ],
        [
            {
                "dish_id": "D0001",
                "name": "Dosa",
                "quantity": 0,
                "unit_price_paise": 15000,
                "line_total_paise": 0,
            }
        ],
        [
            {
                "dish_id": "",
                "name": "Dosa",
                "quantity": 1,
                "unit_price_paise": 15000,
                "line_total_paise": 15000,
            }
        ],
        [valid[0], valid[0]],
    ]
    for bad in bad_snapshots:
        with pytest.raises(ConfirmationStaleError):
            validate_items_snapshot(bad)


def test_request_schemas_strict_validation() -> None:
    assert UpdateCartItemRequest(quantity=2).quantity == 2
    with pytest.raises(ValidationError):
        UpdateCartItemRequest(quantity=0)
    with pytest.raises(ValidationError):
        UpdateCartItemRequest(quantity=True)

    rep = ReplaceCartItemRequest(new_dish_id="  D0002  ", quantity=3)
    assert rep.new_dish_id == "D0002"
    assert rep.quantity == 3
    with pytest.raises(ValidationError):
        ReplaceCartItemRequest(new_dish_id="", quantity=1)

    with pytest.raises(ValidationError):
        PreviewOrderRequest(acknowledge_high_value="yes")  # type: ignore[arg-type]

    req = PlaceOrderRequest(confirmation_id=uuid.uuid4())
    assert isinstance(req.confirmation_id, uuid.UUID)
    with pytest.raises(ValidationError):
        PlaceOrderRequest(confirmation_id="not-a-uuid")  # type: ignore[arg-type]
