"""Typed Pydantic schemas for model-safe catalogue discovery and cart operations."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from app.policies.budget import MAX_ITEM_QUANTITY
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
