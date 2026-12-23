"""Unit tests for commerce schemas, projections, and input validation (no DB needed)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.commerce.models import Cart, CartItem
from app.commerce.schemas import (
    AddToCartRequest,
    MenuRestaurantHeader,
    RestaurantSummary,
    SearchRestaurantsResponse,
    paise_to_inr,
)
from app.db import Base


def test_cart_tables_registered_on_metadata() -> None:
    assert {"carts", "cart_items"} <= set(Base.metadata.tables.keys())
    assert Cart.__table__.primary_key.columns.keys() == ["id"]
    assert CartItem.__table__.primary_key.columns.keys() == ["id"]


def test_model_safe_projections_exclude_description() -> None:
    assert "description" not in RestaurantSummary.model_fields
    assert "description" not in MenuRestaurantHeader.model_fields
    empty = SearchRestaurantsResponse(city="Bengaluru", restaurants=[], total=0, hint="try city")
    assert empty.hint == "try city"


def test_paise_to_inr_exact_conversion() -> None:
    assert paise_to_inr(0) == 0
    assert paise_to_inr(34300) == 343
    assert isinstance(paise_to_inr(34300), int)
    assert paise_to_inr(24950) == Decimal("249.50")


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"dish_id": "", "quantity": 1},
        {"dish_id": "   ", "quantity": 1},
        {"dish_id": "D0001", "quantity": 0},
        {"dish_id": "D0001", "quantity": -1},
        {"dish_id": "D0001", "quantity": 101},
        {"dish_id": "D0001", "quantity": True},
        {"dish_id": "D0001", "quantity": 1.5},
        {"dish_id": "D0001", "quantity": 1, "user_id": "forged"},
    ],
)
def test_add_to_cart_request_rejects_invalid_and_extra_fields(bad_payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AddToCartRequest(**bad_payload)


def test_add_to_cart_request_accepts_valid_payload() -> None:
    req = AddToCartRequest(dish_id="  D0001  ", quantity=2)
    assert req.dish_id == "D0001"
    assert req.quantity == 2
