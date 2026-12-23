"""Typed Pydantic schemas for model-safe catalogue discovery and cart operations."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator

from app.config import MAX_BUDGET_INR
from app.policies.budget import MAX_ITEM_QUANTITY, BudgetConstraintMode
from app.policies.eligibility import DishEligibilityResult


def paise_to_inr(amount_paise: int) -> int | Decimal:
    """Convert integer paise to exact INR rupees without binary floating-point math."""
    rupees, remainder = divmod(amount_paise, 100)
    if remainder == 0:
        return rupees
    return (Decimal(amount_paise) / Decimal(100)).quantize(Decimal("0.01"))


class RestaurantSummary(BaseModel):
    """Model-safe restaurant projection omitting untrusted raw descriptions."""

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    open_hours: str
    is_open: bool
    orderable: bool
    price_band: int
    distance_km: float
    travel_minutes: int
    eta_minutes: int


class SearchRestaurantsResponse(BaseModel):
    """Search result wrapper for GET /api/restaurants."""

    model_config = ConfigDict(frozen=True)

    city: str
    restaurants: list[RestaurantSummary]
    total: int
    # Keep exact schema consistent across REST and MCP.
    hint: str | None = None


class MenuRestaurantHeader(BaseModel):
    """Model-safe restaurant metadata returned with a menu (omits raw description)."""

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    open_hours: str
    is_open: bool
    orderable: bool
    price_band: int
    distance_km: float
    travel_minutes: int


class MenuDishItem(BaseModel):
    """Dish record annotated with deterministic policy eligibility for the caller."""

    model_config = ConfigDict(frozen=True)

    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int | Decimal
    currency: Literal["INR"] = "INR"
    prep_minutes: int
    eta_minutes: int
    rating: float
    eligibility: DishEligibilityResult


class MenuResponse(BaseModel):
    """Full restaurant menu annotated with user-specific eligibility."""

    model_config = ConfigDict(frozen=True)

    restaurant: MenuRestaurantHeader
    dishes: list[MenuDishItem]
    total_dishes: int


class AddToCartRequest(BaseModel):
    """Input payload for POST /api/cart/items."""

    model_config = ConfigDict(extra="forbid")

    dish_id: str
    quantity: Annotated[StrictInt, Field(ge=1, le=MAX_ITEM_QUANTITY)] = 1

    @field_validator("dish_id", mode="before")
    @classmethod
    def _validate_dish_id(cls, value: object) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("dish_id must be a non-blank string.")
        return value.strip()


class CartRestaurantInfo(BaseModel):
    """Model-safe summary of the single restaurant associated with a cart."""

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    city: str
    is_open: bool


class CartItemView(BaseModel):
    """Persisted cart line with authoritative integer-paise snapshot pricing."""

    model_config = ConfigDict(frozen=True)

    dish_id: str
    name: str
    quantity: int
    unit_price_paise: int
    line_total_paise: int
    unit_price: int | Decimal
    line_total: int | Decimal
    currency: Literal["INR"] = "INR"
    prep_minutes: int
    spice_level: int
    veg_type: str
    jain_friendly: bool
    allergens: list[str]


class CartView(BaseModel):
    """Authoritative persisted cart view for the authenticated user."""

    model_config = ConfigDict(frozen=True)

    cart_id: uuid.UUID | None = None
    version: int = 0
    restaurant: CartRestaurantInfo | None = None
    items: list[CartItemView] = Field(default_factory=list)
    item_count: int = 0
    line_count: int = 0
    subtotal_paise: int = 0
    subtotal_inr: int | Decimal = 0
    currency: Literal["INR"] = "INR"
    travel_minutes: int | None = None
    eta_minutes: int | None = None


class UpdateCartItemRequest(BaseModel):
    """Input payload for PATCH /api/cart/items/{dish_id}."""

    model_config = ConfigDict(extra="forbid")

    quantity: Annotated[StrictInt, Field(ge=1, le=MAX_ITEM_QUANTITY)]


class ReplaceCartItemRequest(BaseModel):
    """Input payload for POST /api/cart/items/{old_dish_id}/replace."""

    model_config = ConfigDict(extra="forbid")

    new_dish_id: str
    quantity: Annotated[StrictInt, Field(ge=1, le=MAX_ITEM_QUANTITY)] = 1

    @field_validator("new_dish_id", mode="before")
    @classmethod
    def _validate_new_dish_id(cls, value: object) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("new_dish_id must be a non-blank string.")
        return value.strip()


class PreviewOrderRequest(BaseModel):
    """Input payload for POST /api/orders/preview."""

    model_config = ConfigDict(extra="forbid")

    acknowledge_budget_exceeded: StrictBool = False
    acknowledge_high_value: StrictBool = False
    explicit_limit_inr: Annotated[StrictInt, Field(ge=0, le=MAX_BUDGET_INR)] | None = None
    explicit_limit_mode: BudgetConstraintMode = "at_most"


class PlaceOrderRequest(BaseModel):
    """Input payload for POST /api/orders."""

    model_config = ConfigDict(extra="forbid")

    confirmation_id: uuid.UUID


class SnapshotLineItem(BaseModel):
    """Immutable snapshot line stored in confirmations and orders."""

    model_config = ConfigDict(frozen=True)

    dish_id: str
    name: str
    quantity: int
    unit_price_paise: int
    line_total_paise: int
    unit_price: int | Decimal
    line_total: int | Decimal
    currency: Literal["INR"] = "INR"


class OrderPreviewResponse(BaseModel):
    """Constraint Receipt source returned by preview_order."""

    model_config = ConfigDict(frozen=True)

    confirmation_id: uuid.UUID
    expires_at: datetime
    cart_version: int
    profile_version: int
    restaurant: CartRestaurantInfo
    items: list[SnapshotLineItem]
    subtotal_paise: int
    subtotal_inr: int | Decimal
    currency: Literal["INR"] = "INR"
    eta_minutes: int
    required_acknowledgements: list[str]
    acknowledged: list[str]
    missing_acknowledgements: list[str]
    orderable: bool


class OrderResponse(BaseModel):
    """Persisted order details returned by place_order."""

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    confirmation_id: uuid.UUID
    restaurant_id: str
    status: str
    placed_at: datetime
    eta_minutes: int
    items: list[SnapshotLineItem]
    subtotal_paise: int
    total_paise: int
    subtotal_inr: int | Decimal
    total_inr: int | Decimal
    currency: Literal["INR"] = "INR"


class OrderEventItem(BaseModel):
    """Append-only status transition audit item."""

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    old_status: str | None
    new_status: str
    occurred_at: datetime


class OrderTrackingResponse(BaseModel):
    """Detailed order tracking and cancellation response with simulated progression."""

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    status: str
    placed_at: datetime
    eta_minutes: int
    items: list[SnapshotLineItem]
    subtotal_paise: int
    total_paise: int
    subtotal_inr: int | Decimal
    total_inr: int | Decimal
    currency: Literal["INR"] = "INR"
    restaurant: CartRestaurantInfo
    next_status: str | None
    estimated_minutes_to_next: int | None
    events: list[OrderEventItem]


class OrderSummaryItem(BaseModel):
    """Minimal summary row returned by GET /api/orders."""

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    restaurant_id: str
    restaurant_name: str
    status: str
    placed_at: datetime
    eta_minutes: int
    item_count: int
    subtotal_paise: int
    total_paise: int
    subtotal_inr: int | Decimal
    total_inr: int | Decimal
    currency: Literal["INR"] = "INR"


class OrderListResponse(BaseModel):
    """List of the authenticated user's orders, newest first."""

    model_config = ConfigDict(frozen=True)

    orders: list[OrderSummaryItem]
    total: int
