"""Typed Pydantic output schemas and error payloads for MCP tools.

All monetary values exposed through MCP are INR rupees with an explicit
currency='INR' field; internal integer paise fields are intentionally omitted.
Restaurant raw descriptions are omitted to prevent untrusted prompt injection.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.commerce.schemas import (
    CartView,
    MenuResponse,
    OrderPreviewResponse,
    OrderResponse,
    OrderTrackingResponse,
    SearchRestaurantsResponse,
)
from app.commerce.services import CommerceError


def paise_to_mcp_inr(amount_paise: int) -> int | float:
    """Convert integer paise to a clean JSON-numeric INR value (exact int for whole rupees)."""
    rupees, remainder = divmod(amount_paise, 100)
    if remainder == 0:
        return rupees
    return float((Decimal(amount_paise) / Decimal(100)).quantize(Decimal("0.01")))


class MCPErrorPayload(BaseModel):
    """Structured actionable error returned to MCP clients on domain failures."""

    model_config = ConfigDict(frozen=True)

    code: str
    message: str
    reason_codes: list[str] = Field(default_factory=list)
    declared_allergen_conflicts: list[str] = Field(default_factory=list)
    unverifiable_allergens: list[str] = Field(default_factory=list)
    missing_acknowledgements: list[str] = Field(default_factory=list)
    current_restaurant_id: str | None = None
    requested_restaurant_id: str | None = None
    status: str | None = None
    allergen_note: str | None = None


def build_error_payload(exc: CommerceError) -> MCPErrorPayload:
    """Convert a CommerceError into a sanitized structured MCP error payload."""
    details = exc.details
    reason_codes = list(details.get("reason_codes") or [exc.code])
    return MCPErrorPayload(
        code=exc.code,
        message=exc.message,
        reason_codes=reason_codes,
        declared_allergen_conflicts=list(details.get("declared_allergen_conflicts") or []),
        unverifiable_allergens=list(details.get("unverifiable_allergens") or []),
        missing_acknowledgements=list(details.get("missing_acknowledgements") or []),
        current_restaurant_id=details.get("current_restaurant_id"),
        requested_restaurant_id=details.get("requested_restaurant_id"),
        status=details.get("status"),
        allergen_note=details.get("allergen_note"),
    )


class MCPRestaurantSummary(BaseModel):
    """Model-safe restaurant search item omitting raw descriptions."""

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


class MCPSearchRestaurantsOutput(BaseModel):
    """Typed output for search_restaurants."""

    model_config = ConfigDict(frozen=True)

    city: str
    restaurants: list[MCPRestaurantSummary]
    total: int
    hint: str | None = None


class MCPMenuRestaurantHeader(BaseModel):
    """Model-safe restaurant metadata returned with a menu."""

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


class MCPDishEligibility(BaseModel):
    """Deterministic diet, allergen, city, and availability eligibility summary."""

    model_config = ConfigDict(frozen=True)

    eligible: bool
    reason_codes: list[str]
    declared_allergen_conflicts: list[str]
    unverifiable_allergens: list[str]
    allergen_note: str | None = None


class MCPMenuDishItem(BaseModel):
    """Menu dish entry with INR pricing and caller-specific eligibility."""

    model_config = ConfigDict(frozen=True)

    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int | float
    currency: Literal["INR"] = "INR"
    prep_minutes: int
    eta_minutes: int
    rating: float
    eligibility: MCPDishEligibility


class MCPMenuOutput(BaseModel):
    """Typed output for get_menu."""

    model_config = ConfigDict(frozen=True)

    restaurant: MCPMenuRestaurantHeader
    dishes: list[MCPMenuDishItem]
    total_dishes: int


class MCPCartRestaurantInfo(BaseModel):
    """Model-safe summary of the restaurant attached to a cart or order."""

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    city: str
    is_open: bool


class MCPCartItem(BaseModel):
    """Persisted cart line with INR pricing only."""

    model_config = ConfigDict(frozen=True)

    dish_id: str
    name: str
    quantity: int
    unit_price: int | float
    line_total: int | float
    currency: Literal["INR"] = "INR"
    prep_minutes: int
    spice_level: int
    veg_type: str
    jain_friendly: bool
    allergens: list[str]


class MCPCartOutput(BaseModel):
    """Typed output for add_to_cart, view_cart, update_cart_item, remove/replace_cart_item."""

    model_config = ConfigDict(frozen=True)

    cart_id: uuid.UUID | None = None
    version: int = 0
    restaurant: MCPCartRestaurantInfo | None = None
    items: list[MCPCartItem] = Field(default_factory=list)
    item_count: int = 0
    line_count: int = 0
    subtotal: int | float = 0
    currency: Literal["INR"] = "INR"
    travel_minutes: int | None = None
    eta_minutes: int | None = None


class MCPSnapshotLineItem(BaseModel):
    """Snapshot line item with INR pricing only."""

    model_config = ConfigDict(frozen=True)

    dish_id: str
    name: str
    quantity: int
    unit_price: int | float
    line_total: int | float
    currency: Literal["INR"] = "INR"


class MCPPreviewOrderOutput(BaseModel):
    """Typed output for preview_order (Constraint Receipt source)."""

    model_config = ConfigDict(frozen=True)

    confirmation_id: uuid.UUID
    expires_at: datetime
    cart_version: int
    profile_version: int
    restaurant: MCPCartRestaurantInfo
    items: list[MCPSnapshotLineItem]
    subtotal: int | float
    currency: Literal["INR"] = "INR"
    eta_minutes: int
    required_acknowledgements: list[str]
    acknowledged: list[str]
    missing_acknowledgements: list[str]
    orderable: bool


class MCPOrderOutput(BaseModel):
    """Typed output for place_order."""

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    confirmation_id: uuid.UUID
    restaurant_id: str
    status: str
    placed_at: datetime
    eta_minutes: int
    items: list[MCPSnapshotLineItem]
    subtotal: int | float
    total: int | float
    currency: Literal["INR"] = "INR"


class MCPOrderEventItem(BaseModel):
    """Append-only status transition audit item."""

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    old_status: str | None
    new_status: str
    occurred_at: datetime


class MCPTrackOrderOutput(BaseModel):
    """Typed output for track_order and cancel_order."""

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    status: str
    placed_at: datetime
    eta_minutes: int
    items: list[MCPSnapshotLineItem]
    subtotal: int | float
    total: int | float
    currency: Literal["INR"] = "INR"
    restaurant: MCPCartRestaurantInfo
    next_status: str | None
    estimated_minutes_to_next: int | None
    events: list[MCPOrderEventItem]


def to_mcp_search_output(resp: SearchRestaurantsResponse) -> MCPSearchRestaurantsOutput:
    return MCPSearchRestaurantsOutput(
        city=resp.city,
        restaurants=[MCPRestaurantSummary(**item.model_dump()) for item in resp.restaurants],
        total=resp.total,
        hint=resp.hint,
    )


def to_mcp_menu_output(resp: MenuResponse) -> MCPMenuOutput:
    return MCPMenuOutput(
        restaurant=MCPMenuRestaurantHeader(**resp.restaurant.model_dump()),
        dishes=[
            MCPMenuDishItem(
                id=dish.id,
                restaurant_id=dish.restaurant_id,
                name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                spice_level=dish.spice_level,
                allergens=list(dish.allergens),
                price=float(dish.price) if isinstance(dish.price, Decimal) else dish.price,
                prep_minutes=dish.prep_minutes,
                eta_minutes=dish.eta_minutes,
                rating=dish.rating,
                eligibility=MCPDishEligibility(
                    eligible=dish.eligibility.eligible,
                    reason_codes=list(dish.eligibility.reason_codes),
                    declared_allergen_conflicts=list(dish.eligibility.declared_allergen_conflicts),
                    unverifiable_allergens=list(dish.eligibility.unverifiable_allergens),
                    allergen_note=dish.eligibility.allergen_note,
                ),
            )
            for dish in resp.dishes
        ],
        total_dishes=resp.total_dishes,
    )


def to_mcp_cart_output(cart: CartView) -> MCPCartOutput:
    return MCPCartOutput(
        cart_id=cart.cart_id,
        version=cart.version,
        restaurant=(
            MCPCartRestaurantInfo(**cart.restaurant.model_dump())
            if cart.restaurant is not None
            else None
        ),
        items=[
            MCPCartItem(
                dish_id=item.dish_id,
                name=item.name,
                quantity=item.quantity,
                unit_price=paise_to_mcp_inr(item.unit_price_paise),
                line_total=paise_to_mcp_inr(item.line_total_paise),
                prep_minutes=item.prep_minutes,
                spice_level=item.spice_level,
                veg_type=item.veg_type,
                jain_friendly=item.jain_friendly,
                allergens=list(item.allergens),
            )
            for item in cart.items
        ],
        item_count=cart.item_count,
        line_count=cart.line_count,
        subtotal=paise_to_mcp_inr(cart.subtotal_paise),
        travel_minutes=cart.travel_minutes,
        eta_minutes=cart.eta_minutes,
    )


def _to_mcp_snapshot_items(items: list) -> list[MCPSnapshotLineItem]:
    return [
        MCPSnapshotLineItem(
            dish_id=item.dish_id,
            name=item.name,
            quantity=item.quantity,
            unit_price=paise_to_mcp_inr(item.unit_price_paise),
            line_total=paise_to_mcp_inr(item.line_total_paise),
        )
        for item in items
    ]


def to_mcp_preview_output(preview: OrderPreviewResponse) -> MCPPreviewOrderOutput:
    return MCPPreviewOrderOutput(
        confirmation_id=preview.confirmation_id,
        expires_at=preview.expires_at,
        cart_version=preview.cart_version,
        profile_version=preview.profile_version,
        restaurant=MCPCartRestaurantInfo(**preview.restaurant.model_dump()),
        items=_to_mcp_snapshot_items(preview.items),
        subtotal=paise_to_mcp_inr(preview.subtotal_paise),
        eta_minutes=preview.eta_minutes,
        required_acknowledgements=list(preview.required_acknowledgements),
        acknowledged=list(preview.acknowledged),
        missing_acknowledgements=list(preview.missing_acknowledgements),
        orderable=preview.orderable,
    )


def to_mcp_order_output(order: OrderResponse) -> MCPOrderOutput:
    return MCPOrderOutput(
        id=order.id,
        confirmation_id=order.confirmation_id,
        restaurant_id=order.restaurant_id,
        status=order.status,
        placed_at=order.placed_at,
        eta_minutes=order.eta_minutes,
        items=_to_mcp_snapshot_items(order.items),
        subtotal=paise_to_mcp_inr(order.subtotal_paise),
        total=paise_to_mcp_inr(order.total_paise),
    )


def to_mcp_track_output(tracked: OrderTrackingResponse) -> MCPTrackOrderOutput:
    return MCPTrackOrderOutput(
        id=tracked.id,
        status=tracked.status,
        placed_at=tracked.placed_at,
        eta_minutes=tracked.eta_minutes,
        items=_to_mcp_snapshot_items(tracked.items),
        subtotal=paise_to_mcp_inr(tracked.subtotal_paise),
        total=paise_to_mcp_inr(tracked.total_paise),
        restaurant=MCPCartRestaurantInfo(**tracked.restaurant.model_dump()),
        next_status=tracked.next_status,
        estimated_minutes_to_next=tracked.estimated_minutes_to_next,
        events=[MCPOrderEventItem(**event.model_dump()) for event in tracked.events],
    )
