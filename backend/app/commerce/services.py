"""Framework-agnostic catalogue discovery and persistent single-restaurant cart services."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth.models import Profile
from app.auth.schemas import AuthenticatedUser
from app.commerce.models import Cart, CartItem, Confirmation, Dish, Order, OrderEvent, Restaurant
from app.commerce.schemas import (
    CartItemView,
    CartRestaurantInfo,
    CartView,
    MenuDishItem,
    MenuResponse,
    MenuRestaurantHeader,
    OrderEventItem,
    OrderListResponse,
    OrderPreviewResponse,
    OrderResponse,
    OrderSummaryItem,
    OrderTrackingResponse,
    RestaurantSummary,
    SearchRestaurantsResponse,
    SnapshotLineItem,
    paise_to_inr,
)
from app.config import Settings
from app.policies import (
    MAX_ITEM_QUANTITY,
    BudgetCheckResult,
    BudgetConstraintMode,
    calculate_cart_eta_minutes,
    calculate_line_total_paise,
    calculate_travel_minutes,
    evaluate_budget,
    evaluate_dish_eligibility,
    haversine_distance_km,
    validate_quantity,
)


class CommerceError(Exception):
    """Base structured domain error raised by commerce services."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details or {}


class RestaurantNotFoundError(CommerceError):
    """Raised when a requested restaurant ID does not exist."""

    def __init__(self, restaurant_id: str) -> None:
        super().__init__(
            "RESTAURANT_NOT_FOUND",
            f"Restaurant '{restaurant_id}' was not found.",
            http_status=404,
        )


class DishNotFoundError(CommerceError):
    """Raised when a requested dish ID does not exist."""

    def __init__(self, dish_id: str) -> None:
        super().__init__(
            "DISH_NOT_FOUND",
            f"Dish '{dish_id}' was not found.",
            http_status=404,
        )


class RestaurantClosedError(CommerceError):
    """Raised when attempting to add an item from a closed restaurant."""

    def __init__(self, restaurant_id: str) -> None:
        super().__init__(
            "RESTAURANT_CLOSED",
            f"Restaurant '{restaurant_id}' is currently closed and cannot accept items.",
            http_status=409,
            details={"reason_codes": ["RESTAURANT_CLOSED"]},
        )


class RestaurantConflictError(CommerceError):
    """Raised when adding from a second restaurant while cart holds items from another."""

    def __init__(self, current_restaurant_id: str, requested_restaurant_id: str) -> None:
        super().__init__(
            "RESTAURANT_CONFLICT",
            (
                f"Your cart already contains items from '{current_restaurant_id}'. "
                f"Cannot add items from '{requested_restaurant_id}' without clearing it first."
            ),
            http_status=409,
            details={
                "reason_codes": ["RESTAURANT_CONFLICT"],
                "current_restaurant_id": current_restaurant_id,
                "requested_restaurant_id": requested_restaurant_id,
            },
        )


class PolicyViolationError(CommerceError):
    """Raised when adding a dish violates deterministic diet, allergen, or city policies."""

    def __init__(
        self,
        *,
        code: str,
        message: str,
        reason_codes: tuple[str, ...],
        declared_allergen_conflicts: tuple[str, ...] = (),
        unverifiable_allergens: tuple[str, ...] = (),
        allergen_note: str | None = None,
    ) -> None:
        details: dict[str, Any] = {
            "reason_codes": list(reason_codes),
            "declared_allergen_conflicts": list(declared_allergen_conflicts),
            "unverifiable_allergens": list(unverifiable_allergens),
        }
        if allergen_note is not None:
            details["allergen_note"] = allergen_note
        super().__init__(code, message, http_status=422, details=details)


class InvalidQuantityError(CommerceError):
    """Raised when requested or cumulative item quantity violates 1..MAX_ITEM_QUANTITY."""

    def __init__(self, message: str) -> None:
        super().__init__(
            "INVALID_QUANTITY",
            message,
            http_status=422,
            details={"reason_codes": ["INVALID_QUANTITY"]},
        )


class CartItemNotFoundError(CommerceError):
    """Raised when attempting to edit or remove a dish not present in the user's cart."""

    def __init__(self, dish_id: str) -> None:
        super().__init__(
            "CART_ITEM_NOT_FOUND",
            f"Dish '{dish_id}' is not in your cart.",
            http_status=404,
            details={"reason_codes": ["CART_ITEM_NOT_FOUND"]},
        )


class CartEmptyError(CommerceError):
    """Raised when previewing or placing an order with an empty cart."""

    def __init__(self) -> None:
        super().__init__(
            "CART_EMPTY",
            "Your cart is empty.",
            http_status=409,
            details={"reason_codes": ["CART_EMPTY"]},
        )


class ConfirmationInvalidError(CommerceError):
    """Raised when a confirmation ID does not exist or does not belong to the caller."""

    def __init__(self) -> None:
        super().__init__(
            "CONFIRMATION_INVALID",
            "Confirmation was not found for this user.",
            http_status=404,
            details={"reason_codes": ["CONFIRMATION_INVALID"]},
        )


class ConfirmationExpiredError(CommerceError):
    """Raised when a confirmation has passed its expiry timestamp."""

    def __init__(self) -> None:
        super().__init__(
            "CONFIRMATION_EXPIRED",
            "Confirmation has expired. Please preview your order again.",
            http_status=409,
            details={"reason_codes": ["CONFIRMATION_EXPIRED"]},
        )


class ConfirmationAlreadyUsedError(CommerceError):
    """Raised when a confirmation has already been consumed by an order."""

    def __init__(self) -> None:
        super().__init__(
            "CONFIRMATION_ALREADY_USED",
            "Confirmation has already been used for an order.",
            http_status=409,
            details={"reason_codes": ["CONFIRMATION_ALREADY_USED"]},
        )


class ConfirmationStaleError(CommerceError):
    """Raised when cart or profile changed after the confirmation was issued."""

    def __init__(self, message: str = "Order preview is stale. Please preview again.") -> None:
        super().__init__(
            "CONFIRMATION_STALE",
            message,
            http_status=409,
            details={"reason_codes": ["CONFIRMATION_STALE"]},
        )


class PricesChangedError(CommerceError):
    """Raised when current catalogue prices diverge from the preview snapshot."""

    def __init__(self) -> None:
        super().__init__(
            "PRICES_CHANGED",
            "One or more dish prices changed since preview. Please preview your order again.",
            http_status=409,
            details={"reason_codes": ["PRICES_CHANGED"]},
        )


class AcknowledgementRequiredError(CommerceError):
    """Raised when required budget or high-value acknowledgements are missing."""

    def __init__(self, missing: list[str]) -> None:
        reason_codes: list[str] = []
        if "budget_exceeded" in missing:
            reason_codes.append("PROFILE_BUDGET_APPROVAL_REQUIRED")
        if "high_value" in missing:
            reason_codes.append("HIGH_VALUE_APPROVAL_REQUIRED")
        primary_code = (
            "HIGH_VALUE_APPROVAL_REQUIRED"
            if "high_value" in missing
            else "PROFILE_BUDGET_APPROVAL_REQUIRED"
        )
        super().__init__(
            primary_code,
            f"Explicit acknowledgement required before placing order: {', '.join(missing)}.",
            http_status=409,
            details={
                "reason_codes": reason_codes,
                "missing_acknowledgements": missing,
            },
        )


ORDER_PROGRESSION: tuple[str, ...] = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
)
PROGRESSION_STAGES: tuple[str, ...] = ORDER_PROGRESSION[1:]
TERMINAL_ORDER_STATUSES: frozenset[str] = frozenset({"DELIVERED", "CANCELLED"})
CANCELLABLE_ORDER_STATUSES: frozenset[str] = frozenset({"PLACED", "ACCEPTED"})


class OrderNotFoundError(CommerceError):
    """Raised when an order does not exist or does not belong to the caller."""

    def __init__(self, order_id: uuid.UUID) -> None:
        super().__init__(
            "ORDER_NOT_FOUND",
            f"Order '{order_id}' was not found.",
            http_status=404,
            details={"reason_codes": ["ORDER_NOT_FOUND"]},
        )


class CancellationTooLateError(CommerceError):
    """Raised when cancelling an order already in PREPARING or OUT_FOR_DELIVERY."""

    def __init__(self, current_status: str) -> None:
        super().__init__(
            "CANCELLATION_TOO_LATE",
            f"Order cannot be cancelled once it has reached '{current_status}'.",
            http_status=409,
            details={
                "reason_codes": ["CANCELLATION_TOO_LATE"],
                "status": current_status,
            },
        )


class OrderAlreadyTerminalError(CommerceError):
    """Raised when mutating or cancelling an order already in a terminal state."""

    def __init__(self, current_status: str) -> None:
        super().__init__(
            "ORDER_ALREADY_TERMINAL",
            f"Order is already in terminal state '{current_status}'.",
            http_status=409,
            details={
                "reason_codes": ["ORDER_ALREADY_TERMINAL"],
                "status": current_status,
            },
        )


@dataclass(frozen=True)
class OrderSimulatorConfig:
    """Deterministic timestamp-driven order status progression thresholds."""

    accepted_fraction: float = 0.10
    preparing_fraction: float = 0.25
    out_for_delivery_fraction: float = 0.50
    delivered_fraction: float = 1.00
    accepted_floor_seconds: int = 10
    preparing_floor_seconds: int = 25
    out_for_delivery_floor_seconds: int = 50
    delivered_floor_seconds: int = 90

    def __post_init__(self) -> None:
        fractions = (
            self.accepted_fraction,
            self.preparing_fraction,
            self.out_for_delivery_fraction,
            self.delivered_fraction,
        )
        if not all(0.0 < value <= 1.0 for value in fractions):
            raise ValueError("Order stage fractions must be within (0, 1].")
        if not (fractions[0] < fractions[1] < fractions[2] < fractions[3]):
            raise ValueError("Order stage fractions must be strictly increasing.")

        floors = (
            self.accepted_floor_seconds,
            self.preparing_floor_seconds,
            self.out_for_delivery_floor_seconds,
            self.delivered_floor_seconds,
        )
        if any(value < 0 for value in floors):
            raise ValueError("Order stage floor seconds must be non-negative.")
        if not (floors[0] <= floors[1] <= floors[2] <= floors[3]):
            raise ValueError("Order stage floor seconds must be non-decreasing.")

    @classmethod
    def from_settings(cls, settings: Settings) -> OrderSimulatorConfig:
        """Build simulator thresholds from application Settings."""
        return cls(
            accepted_fraction=settings.order_stage_accepted_fraction,
            preparing_fraction=settings.order_stage_preparing_fraction,
            out_for_delivery_fraction=settings.order_stage_out_for_delivery_fraction,
            delivered_fraction=settings.order_stage_delivered_fraction,
            accepted_floor_seconds=settings.order_stage_accepted_floor_seconds,
            preparing_floor_seconds=settings.order_stage_preparing_floor_seconds,
            out_for_delivery_floor_seconds=settings.order_stage_out_for_delivery_floor_seconds,
            delivered_floor_seconds=settings.order_stage_delivered_floor_seconds,
        )

    def stage_thresholds_seconds(self, eta_minutes: int) -> dict[str, Decimal]:
        """Compute exact threshold offsets (in seconds) for each post-PLACED stage."""
        eta_seconds = Decimal(max(0, eta_minutes) * 60)
        specs = (
            ("ACCEPTED", self.accepted_fraction, self.accepted_floor_seconds),
            ("PREPARING", self.preparing_fraction, self.preparing_floor_seconds),
            (
                "OUT_FOR_DELIVERY",
                self.out_for_delivery_fraction,
                self.out_for_delivery_floor_seconds,
            ),
            ("DELIVERED", self.delivered_fraction, self.delivered_floor_seconds),
        )
        return {
            stage: max(eta_seconds * Decimal(str(fraction)), Decimal(floor_seconds))
            for stage, fraction, floor_seconds in specs
        }


@dataclass(frozen=True)
class OrderProgression:
    """Computed effective status, intermediate transitions, and next-stage estimate."""

    status: str
    transitions: tuple[tuple[str, str, datetime], ...]
    next_status: str | None
    estimated_minutes_to_next: int | None


def _ensure_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def compute_order_progression(
    current_status: str,
    placed_at: datetime,
    eta_minutes: int,
    now: datetime,
    *,
    config: OrderSimulatorConfig | None = None,
) -> OrderProgression:
    """Deterministically advance an order status from timestamps without regressing."""
    if current_status in TERMINAL_ORDER_STATUSES:
        return OrderProgression(
            status=current_status,
            transitions=(),
            next_status=None,
            estimated_minutes_to_next=None,
        )
    if current_status not in ORDER_PROGRESSION:
        raise ValueError(f"Unsupported order status: {current_status!r}")

    sim_config = config if config is not None else OrderSimulatorConfig()
    placed = _ensure_utc(placed_at)
    current = _ensure_utc(now)
    elapsed_us = max(0, (current - placed) // timedelta(microseconds=1))
    elapsed_seconds = Decimal(elapsed_us) / Decimal(1_000_000)

    thresholds = sim_config.stage_thresholds_seconds(eta_minutes)
    current_idx = ORDER_PROGRESSION.index(current_status)
    computed_idx = 0
    for idx, stage in enumerate(PROGRESSION_STAGES, start=1):
        if elapsed_seconds >= thresholds[stage]:
            computed_idx = idx

    target_idx = max(current_idx, computed_idx)
    transitions: list[tuple[str, str, datetime]] = []
    for idx in range(current_idx, target_idx):
        old_stage = ORDER_PROGRESSION[idx]
        new_stage = ORDER_PROGRESSION[idx + 1]
        threshold_us = int(
            (thresholds[new_stage] * Decimal(1_000_000)).to_integral_value(rounding=ROUND_CEILING)
        )
        occurred_at = min(current, placed + timedelta(microseconds=threshold_us))
        transitions.append((old_stage, new_stage, occurred_at))

    effective_status = ORDER_PROGRESSION[target_idx]
    if effective_status in TERMINAL_ORDER_STATUSES:
        return OrderProgression(
            status=effective_status,
            transitions=tuple(transitions),
            next_status=None,
            estimated_minutes_to_next=None,
        )

    next_status = ORDER_PROGRESSION[target_idx + 1]
    remaining_seconds = max(Decimal(0), thresholds[next_status] - elapsed_seconds)
    estimated_minutes_to_next = int(
        (remaining_seconds / Decimal(60)).to_integral_value(rounding=ROUND_CEILING)
    )
    return OrderProgression(
        status=effective_status,
        transitions=tuple(transitions),
        next_status=next_status,
        estimated_minutes_to_next=estimated_minutes_to_next,
    )


def evaluate_cancellation_status(current_status: str) -> None:
    """Validate whether an order in current_status may be cancelled."""
    if current_status in TERMINAL_ORDER_STATUSES:
        raise OrderAlreadyTerminalError(current_status)
    if current_status not in CANCELLABLE_ORDER_STATUSES:
        raise CancellationTooLateError(current_status)


def derive_required_acknowledgements(budget_result: BudgetCheckResult) -> list[str]:
    """Derive deterministic confirmation acknowledgement keys from BudgetCheckResult."""
    required: list[str] = []
    if budget_result.profile_budget_ack_required:
        required.append("budget_exceeded")
    if budget_result.high_value_approval_required:
        required.append("high_value")
    return required


def build_acknowledged_flags(
    *,
    acknowledge_budget_exceeded: bool = False,
    acknowledge_high_value: bool = False,
) -> list[str]:
    """Return canonical list of explicitly acknowledged confirmation flags."""
    flags: list[str] = []
    if acknowledge_budget_exceeded:
        flags.append("budget_exceeded")
    if acknowledge_high_value:
        flags.append("high_value")
    return flags


def find_missing_acknowledgements(required: list[str], acknowledged: list[str]) -> list[str]:
    """Return required acknowledgement keys not present in acknowledged flags."""
    ack_set = set(acknowledged)
    return [key for key in required if key not in ack_set]


def is_confirmation_expired(expires_at: datetime, now: datetime) -> bool:
    """Compare UTC-aware confirmation expiry against current timestamp."""
    exp = expires_at if expires_at.tzinfo is not None else expires_at.replace(tzinfo=UTC)
    current = now if now.tzinfo is not None else now.replace(tzinfo=UTC)
    return exp <= current


def validate_items_snapshot(snapshot: object) -> list[dict[str, Any]]:
    """Validate snapshot structure and line-total arithmetic strictly in integer paise."""
    if not isinstance(snapshot, list) or not snapshot:
        raise ConfirmationStaleError("Order preview snapshot is empty or invalid.")

    validated: list[dict[str, Any]] = []
    seen_dish_ids: set[str] = set()
    for entry in snapshot:
        if not isinstance(entry, dict):
            raise ConfirmationStaleError("Order preview snapshot entry is invalid.")
        dish_id = entry.get("dish_id")
        name = entry.get("name")
        quantity = entry.get("quantity")
        unit_price_paise = entry.get("unit_price_paise")
        line_total_paise = entry.get("line_total_paise")

        if not isinstance(dish_id, str) or not dish_id.strip() or dish_id in seen_dish_ids:
            raise ConfirmationStaleError("Order preview snapshot contains invalid dish IDs.")
        if not isinstance(name, str) or not name.strip():
            raise ConfirmationStaleError("Order preview snapshot contains an invalid dish name.")
        try:
            expected_line_total = calculate_line_total_paise(unit_price_paise, quantity)
        except ValueError:
            raise ConfirmationStaleError(
                "Order preview snapshot contains invalid quantity or pricing."
            ) from None
        if (
            isinstance(line_total_paise, bool)
            or not isinstance(line_total_paise, int)
            or line_total_paise != expected_line_total
        ):
            raise ConfirmationStaleError("Order preview snapshot line total mismatch.")

        seen_dish_ids.add(dish_id)
        validated.append(
            {
                "dish_id": dish_id,
                "name": name,
                "quantity": quantity,
                "unit_price_paise": unit_price_paise,
                "line_total_paise": line_total_paise,
            }
        )
    return validated


def _snapshot_to_line_items(snapshot: list[dict[str, Any]]) -> list[SnapshotLineItem]:
    return [
        SnapshotLineItem(
            dish_id=entry["dish_id"],
            name=entry["name"],
            quantity=entry["quantity"],
            unit_price_paise=entry["unit_price_paise"],
            line_total_paise=entry["line_total_paise"],
            unit_price=paise_to_inr(entry["unit_price_paise"]),
            line_total=paise_to_inr(entry["line_total_paise"]),
        )
        for entry in snapshot
    ]


def _distance_and_travel(
    user: AuthenticatedUser,
    restaurant: Restaurant,
) -> tuple[float, int]:
    distance_km = haversine_distance_km(user.lat, user.lng, restaurant.lat, restaurant.lng)
    travel_minutes = calculate_travel_minutes(distance_km)
    return round(distance_km, 2), travel_minutes


ZERO_QUERY_SEARCH_HINT = (
    "No matches found for that query. query matches restaurant, cuisine, or dish names "
    "(substring only); try city + cuisine filters or a short dish keyword instead of a "
    "descriptive sentence."
)


async def search_restaurants(
    session: AsyncSession,
    user: AuthenticatedUser,
    *,
    city: str | None = None,
    cuisine: str | None = None,
    query: str | None = None,
    min_rating: float | None = None,
    max_price_band: int | None = None,
    max_eta_minutes: int | None = None,
    veg_only: bool = False,
    limit: int = 50,
) -> SearchRestaurantsResponse:
    """Search restaurants using model-safe projections (omitting raw description).

    Closed restaurants remain discoverable with orderable=False. Text queries
    match restaurant name, cuisine, or dish names (deduped via subquery)—never
    untrusted description text.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or not (1 <= limit <= 200):
        raise CommerceError("INVALID_LIMIT", "limit must be an integer between 1 and 200.")

    effective_city = city.strip() if city and city.strip() else user.city
    cleaned_query = query.strip() if query and query.strip() else None
    stmt = select(Restaurant).where(func.lower(Restaurant.city) == effective_city.casefold())

    if cuisine and cuisine.strip():
        stmt = stmt.where(func.lower(Restaurant.cuisine) == cuisine.strip().casefold())
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= Decimal(str(min_rating)))
    if max_price_band is not None:
        stmt = stmt.where(Restaurant.price_band <= max_price_band)
    if cleaned_query is not None:
        pattern = f"%{cleaned_query}%"
        dish_match_ids = select(Dish.restaurant_id).where(Dish.name.ilike(pattern)).distinct()
        stmt = stmt.where(
            Restaurant.name.ilike(pattern)
            | Restaurant.cuisine.ilike(pattern)
            | Restaurant.id.in_(dish_match_ids)
        )
    if veg_only:
        veg_restaurant_ids = select(Dish.restaurant_id).where(Dish.veg_type == "veg").distinct()
        stmt = stmt.where(Restaurant.id.in_(veg_restaurant_ids))

    restaurants = (await session.execute(stmt)).scalars().all()
    if not restaurants:
        return SearchRestaurantsResponse(
            city=effective_city,
            restaurants=[],
            total=0,
            hint=ZERO_QUERY_SEARCH_HINT if cleaned_query is not None else None,
        )

    r_ids = [r.id for r in restaurants]
    prep_rows = (
        await session.execute(
            select(Dish.restaurant_id, func.min(Dish.prep_minutes))
            .where(Dish.restaurant_id.in_(r_ids))
            .group_by(Dish.restaurant_id)
        )
    ).all()
    min_prep_by_r = {str(rid): int(min_prep) for rid, min_prep in prep_rows}

    summaries: list[RestaurantSummary] = []
    for r in restaurants:
        distance_km, travel_minutes = _distance_and_travel(user, r)
        eta_minutes = min_prep_by_r.get(r.id, 0) + travel_minutes
        if max_eta_minutes is not None and eta_minutes > max_eta_minutes:
            continue
        summaries.append(
            RestaurantSummary(
                id=r.id,
                name=r.name,
                city=r.city,
                cuisine=r.cuisine,
                rating=float(r.rating),
                open_hours=r.open_hours,
                is_open=r.is_open,
                orderable=r.is_open,
                price_band=r.price_band,
                distance_km=distance_km,
                travel_minutes=travel_minutes,
                eta_minutes=eta_minutes,
            )
        )

    summaries.sort(key=lambda item: (not item.is_open, -item.rating, item.eta_minutes, item.id))
    limited = summaries[:limit]
    return SearchRestaurantsResponse(
        city=restaurants[0].city,
        restaurants=limited,
        total=len(limited),
        hint=ZERO_QUERY_SEARCH_HINT if (not limited and cleaned_query is not None) else None,
    )


async def get_menu(
    session: AsyncSession,
    user: AuthenticatedUser,
    restaurant_id: str,
) -> MenuResponse:
    """Return all dishes for a restaurant annotated with user-specific eligibility."""
    cleaned_id = restaurant_id.strip()
    restaurant = await session.get(Restaurant, cleaned_id)
    if restaurant is None:
        raise RestaurantNotFoundError(cleaned_id)

    dishes = (
        (
            await session.execute(
                select(Dish).where(Dish.restaurant_id == restaurant.id).order_by(Dish.id)
            )
        )
        .scalars()
        .all()
    )

    distance_km, travel_minutes = _distance_and_travel(user, restaurant)
    header = MenuRestaurantHeader(
        id=restaurant.id,
        name=restaurant.name,
        city=restaurant.city,
        cuisine=restaurant.cuisine,
        rating=float(restaurant.rating),
        open_hours=restaurant.open_hours,
        is_open=restaurant.is_open,
        orderable=restaurant.is_open,
        price_band=restaurant.price_band,
        distance_km=distance_km,
        travel_minutes=travel_minutes,
    )

    menu_items: list[MenuDishItem] = []
    for dish in dishes:
        eta_minutes = dish.prep_minutes + travel_minutes
        eligibility = evaluate_dish_eligibility(
            user_diet=user.diet,
            user_allergens=user.allergens,
            dish_veg_type=dish.veg_type,
            dish_jain_friendly=dish.jain_friendly,
            dish_allergens=dish.allergens,
            restaurant_is_open=restaurant.is_open,
            user_city=user.city,
            restaurant_city=restaurant.city,
        )
        menu_items.append(
            MenuDishItem(
                id=dish.id,
                restaurant_id=dish.restaurant_id,
                name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                spice_level=dish.spice_level,
                allergens=list(dish.allergens),
                price=paise_to_inr(dish.price_paise),
                prep_minutes=dish.prep_minutes,
                eta_minutes=eta_minutes,
                rating=float(dish.rating),
                eligibility=eligibility,
            )
        )

    return MenuResponse(
        restaurant=header,
        dishes=menu_items,
        total_dishes=len(menu_items),
    )


def _build_cart_view(
    user: AuthenticatedUser,
    cart: Cart | None,
) -> CartView:
    if cart is None or not cart.items or cart.restaurant is None:
        return CartView(
            cart_id=cart.id if cart is not None else None,
            version=cart.version if cart is not None else 0,
        )

    restaurant = cart.restaurant
    _, travel_minutes = _distance_and_travel(user, restaurant)

    sorted_items = sorted(cart.items, key=lambda item: item.dish_id)
    views: list[CartItemView] = []
    subtotal_paise = 0
    item_count = 0
    prep_times: list[int] = []

    for item in sorted_items:
        dish = item.dish
        line_total_paise = calculate_line_total_paise(item.unit_price_paise, item.quantity)
        subtotal_paise += line_total_paise
        item_count += item.quantity
        prep_times.append(dish.prep_minutes)
        views.append(
            CartItemView(
                dish_id=item.dish_id,
                name=dish.name,
                quantity=item.quantity,
                unit_price_paise=item.unit_price_paise,
                line_total_paise=line_total_paise,
                unit_price=paise_to_inr(item.unit_price_paise),
                line_total=paise_to_inr(line_total_paise),
                prep_minutes=dish.prep_minutes,
                spice_level=dish.spice_level,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                allergens=list(dish.allergens),
            )
        )

    eta_minutes = calculate_cart_eta_minutes(
        prep_times,
        restaurant.lat,
        restaurant.lng,
        user.lat,
        user.lng,
    )
    return CartView(
        cart_id=cart.id,
        version=cart.version,
        restaurant=CartRestaurantInfo(
            id=restaurant.id,
            name=restaurant.name,
            city=restaurant.city,
            is_open=restaurant.is_open,
        ),
        items=views,
        item_count=item_count,
        line_count=len(views),
        subtotal_paise=subtotal_paise,
        subtotal_inr=paise_to_inr(subtotal_paise),
        travel_minutes=travel_minutes,
        eta_minutes=eta_minutes,
    )


async def _load_cart_with_items(session: AsyncSession, user_id: uuid.UUID) -> Cart | None:
    return (
        await session.execute(
            select(Cart)
            .where(Cart.user_id == user_id)
            .options(
                selectinload(Cart.restaurant),
                selectinload(Cart.items).selectinload(CartItem.dish),
            )
        )
    ).scalar_one_or_none()


async def view_cart(session: AsyncSession, user: AuthenticatedUser) -> CartView:
    """Return the authenticated user's persisted cart or an empty cart view."""
    cart = await _load_cart_with_items(session, user.user_id)
    return _build_cart_view(user, cart)


async def add_to_cart(
    session: AsyncSession,
    user: AuthenticatedUser,
    dish_id: str,
    quantity: int = 1,
) -> CartView:
    """Validate policies and atomically add/increment a dish in the user's single-restaurant cart.

    Caller must pass an AsyncSession with no open transaction so the entire
    mutation runs inside one explicit transaction boundary.
    """
    try:
        validated_qty = validate_quantity(quantity)
    except ValueError as exc:
        raise InvalidQuantityError(str(exc)) from None

    cleaned_dish_id = dish_id.strip() if isinstance(dish_id, str) else ""
    if not cleaned_dish_id:
        raise DishNotFoundError(str(dish_id))

    now = datetime.now(UTC)
    async with session.begin():
        row = (
            await session.execute(
                select(Dish, Restaurant)
                .join(Restaurant, Restaurant.id == Dish.restaurant_id)
                .where(Dish.id == cleaned_dish_id)
            )
        ).one_or_none()
        if row is None:
            raise DishNotFoundError(cleaned_dish_id)

        dish, restaurant = row
        if not restaurant.is_open:
            raise RestaurantClosedError(restaurant.id)

        eligibility = evaluate_dish_eligibility(
            user_diet=user.diet,
            user_allergens=user.allergens,
            dish_veg_type=dish.veg_type,
            dish_jain_friendly=dish.jain_friendly,
            dish_allergens=dish.allergens,
            restaurant_is_open=restaurant.is_open,
            user_city=user.city,
            restaurant_city=restaurant.city,
        )
        if not eligibility.eligible:
            raise PolicyViolationError(
                code=eligibility.reason_codes[0],
                message=(
                    f"Dish '{dish.id}' cannot be added due to policy restrictions: "
                    f"{', '.join(eligibility.reason_codes)}."
                ),
                reason_codes=eligibility.reason_codes,
                declared_allergen_conflicts=eligibility.declared_allergen_conflicts,
                unverifiable_allergens=eligibility.unverifiable_allergens,
                allergen_note=eligibility.allergen_note,
            )

        # Ensure one row per user safely under concurrent first-add requests.
        create_stmt = (
            pg_insert(Cart)
            .values(
                id=uuid.uuid4(),
                user_id=user.user_id,
                restaurant_id=restaurant.id,
                version=1,
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_nothing(index_elements=[Cart.user_id])
            .returning(Cart.id)
        )
        created_cart_id = (await session.execute(create_stmt)).scalar_one_or_none()
        cart_was_created = created_cart_id is not None

        cart = (
            await session.execute(
                select(Cart).where(Cart.user_id == user.user_id).with_for_update()
            )
        ).scalar_one()

        existing_items = (
            (await session.execute(select(CartItem).where(CartItem.cart_id == cart.id)))
            .scalars()
            .all()
        )

        if existing_items and cart.restaurant_id != restaurant.id:
            raise RestaurantConflictError(
                current_restaurant_id=cart.restaurant_id or "unknown",
                requested_restaurant_id=restaurant.id,
            )

        existing_line = next((item for item in existing_items if item.dish_id == dish.id), None)
        if existing_line is not None:
            new_qty = existing_line.quantity + validated_qty
            if new_qty > MAX_ITEM_QUANTITY:
                raise InvalidQuantityError(
                    f"Cumulative quantity for dish '{dish.id}' cannot exceed {MAX_ITEM_QUANTITY}."
                )
            existing_line.quantity = new_qty
            existing_line.unit_price_paise = dish.price_paise
            existing_line.updated_at = now
        else:
            session.add(
                CartItem(
                    id=uuid.uuid4(),
                    cart_id=cart.id,
                    dish_id=dish.id,
                    quantity=validated_qty,
                    unit_price_paise=dish.price_paise,
                    created_at=now,
                    updated_at=now,
                )
            )

        cart.restaurant_id = restaurant.id
        if not cart_was_created:
            cart.version += 1
        cart.updated_at = now
        # Explicit flush required because session factory sets autoflush=False.
        await session.flush()

        # Load fresh view inside the same transaction before commit.
        # populate_existing ensures we reflect the updated cart version and items.
        loaded_cart = (
            await session.execute(
                select(Cart)
                .where(Cart.id == cart.id)
                .execution_options(populate_existing=True)
                .options(
                    selectinload(Cart.restaurant),
                    selectinload(Cart.items).selectinload(CartItem.dish),
                )
            )
        ).scalar_one()
        result = _build_cart_view(user, loaded_cart)

    return result


async def _reload_cart_view(
    session: AsyncSession,
    user: AuthenticatedUser,
    cart_id: uuid.UUID,
) -> CartView:
    loaded_cart = (
        await session.execute(
            select(Cart)
            .where(Cart.id == cart_id)
            .execution_options(populate_existing=True)
            .options(
                selectinload(Cart.restaurant),
                selectinload(Cart.items).selectinload(CartItem.dish),
            )
        )
    ).scalar_one()
    return _build_cart_view(user, loaded_cart)


async def update_cart_item(
    session: AsyncSession,
    user: AuthenticatedUser,
    dish_id: str,
    quantity: int,
) -> CartView:
    """Update quantity (1..100) for an existing cart item and increment cart.version."""
    try:
        validated_qty = validate_quantity(quantity)
    except ValueError as exc:
        raise InvalidQuantityError(str(exc)) from None

    cleaned_dish_id = dish_id.strip() if isinstance(dish_id, str) else ""
    if not cleaned_dish_id:
        raise CartItemNotFoundError(str(dish_id))

    now = datetime.now(UTC)
    async with session.begin():
        cart = (
            await session.execute(
                select(Cart).where(Cart.user_id == user.user_id).with_for_update()
            )
        ).scalar_one_or_none()
        if cart is None:
            raise CartItemNotFoundError(cleaned_dish_id)

        item = (
            await session.execute(
                select(CartItem).where(
                    CartItem.cart_id == cart.id,
                    CartItem.dish_id == cleaned_dish_id,
                )
            )
        ).scalar_one_or_none()
        if item is None:
            raise CartItemNotFoundError(cleaned_dish_id)

        item.quantity = validated_qty
        item.updated_at = now
        cart.version += 1
        cart.updated_at = now
        await session.flush()

        return await _reload_cart_view(session, user, cart.id)


async def remove_from_cart(
    session: AsyncSession,
    user: AuthenticatedUser,
    dish_id: str,
) -> CartView:
    """Remove an existing item; resets restaurant_id to NULL if cart becomes empty."""
    cleaned_dish_id = dish_id.strip() if isinstance(dish_id, str) else ""
    if not cleaned_dish_id:
        raise CartItemNotFoundError(str(dish_id))

    now = datetime.now(UTC)
    async with session.begin():
        cart = (
            await session.execute(
                select(Cart).where(Cart.user_id == user.user_id).with_for_update()
            )
        ).scalar_one_or_none()
        if cart is None:
            raise CartItemNotFoundError(cleaned_dish_id)

        existing_items = (
            (await session.execute(select(CartItem).where(CartItem.cart_id == cart.id)))
            .scalars()
            .all()
        )
        target = next((item for item in existing_items if item.dish_id == cleaned_dish_id), None)
        if target is None:
            raise CartItemNotFoundError(cleaned_dish_id)

        await session.delete(target)
        if len(existing_items) == 1:
            cart.restaurant_id = None
        cart.version += 1
        cart.updated_at = now
        await session.flush()

        return await _reload_cart_view(session, user, cart.id)


async def replace_cart_item(
    session: AsyncSession,
    user: AuthenticatedUser,
    old_dish_id: str,
    new_dish_id: str,
    quantity: int = 1,
) -> CartView:
    """Atomically validate replacement dish before removing old item (single version bump)."""
    try:
        validated_qty = validate_quantity(quantity)
    except ValueError as exc:
        raise InvalidQuantityError(str(exc)) from None

    cleaned_old = old_dish_id.strip() if isinstance(old_dish_id, str) else ""
    cleaned_new = new_dish_id.strip() if isinstance(new_dish_id, str) else ""
    if not cleaned_old:
        raise CartItemNotFoundError(str(old_dish_id))
    if not cleaned_new:
        raise DishNotFoundError(str(new_dish_id))

    now = datetime.now(UTC)
    async with session.begin():
        cart = (
            await session.execute(
                select(Cart).where(Cart.user_id == user.user_id).with_for_update()
            )
        ).scalar_one_or_none()
        if cart is None:
            raise CartItemNotFoundError(cleaned_old)

        existing_items = (
            (await session.execute(select(CartItem).where(CartItem.cart_id == cart.id)))
            .scalars()
            .all()
        )
        old_item = next((item for item in existing_items if item.dish_id == cleaned_old), None)
        if old_item is None:
            raise CartItemNotFoundError(cleaned_old)

        # Validate replacement completely BEFORE removing old_item.
        row = (
            await session.execute(
                select(Dish, Restaurant)
                .join(Restaurant, Restaurant.id == Dish.restaurant_id)
                .where(Dish.id == cleaned_new)
            )
        ).one_or_none()
        if row is None:
            raise DishNotFoundError(cleaned_new)

        new_dish, new_restaurant = row
        if not new_restaurant.is_open:
            raise RestaurantClosedError(new_restaurant.id)

        eligibility = evaluate_dish_eligibility(
            user_diet=user.diet,
            user_allergens=user.allergens,
            dish_veg_type=new_dish.veg_type,
            dish_jain_friendly=new_dish.jain_friendly,
            dish_allergens=new_dish.allergens,
            restaurant_is_open=new_restaurant.is_open,
            user_city=user.city,
            restaurant_city=new_restaurant.city,
        )
        if not eligibility.eligible:
            raise PolicyViolationError(
                code=eligibility.reason_codes[0],
                message=(
                    f"Dish '{new_dish.id}' cannot replace '{old_item.dish_id}' due to policy "
                    f"restrictions: {', '.join(eligibility.reason_codes)}."
                ),
                reason_codes=eligibility.reason_codes,
                declared_allergen_conflicts=eligibility.declared_allergen_conflicts,
                unverifiable_allergens=eligibility.unverifiable_allergens,
                allergen_note=eligibility.allergen_note,
            )

        if cart.restaurant_id is not None and new_restaurant.id != cart.restaurant_id:
            raise RestaurantConflictError(
                current_restaurant_id=cart.restaurant_id,
                requested_restaurant_id=new_restaurant.id,
            )

        if cleaned_new == cleaned_old:
            old_item.quantity = validated_qty
            old_item.unit_price_paise = new_dish.price_paise
            old_item.updated_at = now
        else:
            existing_new = next(
                (item for item in existing_items if item.dish_id == cleaned_new),
                None,
            )
            if existing_new is not None:
                merged_qty = existing_new.quantity + validated_qty
                if merged_qty > MAX_ITEM_QUANTITY:
                    raise InvalidQuantityError(
                        f"Cumulative quantity for dish '{new_dish.id}' cannot exceed "
                        f"{MAX_ITEM_QUANTITY}."
                    )
                existing_new.quantity = merged_qty
                existing_new.unit_price_paise = new_dish.price_paise
                existing_new.updated_at = now
                await session.delete(old_item)
            else:
                await session.delete(old_item)
                await session.flush()
                session.add(
                    CartItem(
                        id=uuid.uuid4(),
                        cart_id=cart.id,
                        dish_id=new_dish.id,
                        quantity=validated_qty,
                        unit_price_paise=new_dish.price_paise,
                        created_at=now,
                        updated_at=now,
                    )
                )

        cart.restaurant_id = new_restaurant.id
        cart.version += 1
        cart.updated_at = now
        await session.flush()

        return await _reload_cart_view(session, user, cart.id)


async def preview_order(
    session: AsyncSession,
    user: AuthenticatedUser,
    *,
    acknowledge_budget_exceeded: bool = False,
    acknowledge_high_value: bool = False,
    explicit_limit_paise: int | None = None,
    explicit_limit_mode: BudgetConstraintMode = "at_most",
    ttl_seconds: int = 300,
    now: datetime | None = None,
) -> OrderPreviewResponse:
    """Create a version-bound, expiring confirmation snapshot from authoritative DB prices."""
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive.")

    current_time = now if now is not None else datetime.now(UTC)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=UTC)

    async with session.begin():
        cart = (
            await session.execute(
                select(Cart).where(Cart.user_id == user.user_id).with_for_update()
            )
        ).scalar_one_or_none()
        if cart is None or cart.restaurant_id is None:
            raise CartEmptyError()

        cart_items = (
            (
                await session.execute(
                    select(CartItem).where(CartItem.cart_id == cart.id).order_by(CartItem.dish_id)
                )
            )
            .scalars()
            .all()
        )
        if not cart_items:
            raise CartEmptyError()

        profile = await session.get(Profile, user.user_id)
        if profile is None:
            raise ConfirmationStaleError("User profile is missing.")

        restaurant = await session.get(Restaurant, cart.restaurant_id)
        if restaurant is None or not restaurant.is_open:
            raise RestaurantClosedError(cart.restaurant_id)

        dish_ids = [item.dish_id for item in cart_items]
        dishes = (await session.execute(select(Dish).where(Dish.id.in_(dish_ids)))).scalars().all()
        dish_map = {dish.id: dish for dish in dishes}

        prices_updated = False
        snapshot: list[dict[str, Any]] = []
        prep_times: list[int] = []
        subtotal_paise = 0

        for item in cart_items:
            dish = dish_map.get(item.dish_id)
            if dish is None or dish.restaurant_id != restaurant.id:
                raise DishNotFoundError(item.dish_id)

            eligibility = evaluate_dish_eligibility(
                user_diet=profile.diet,
                user_allergens=profile.allergens,
                dish_veg_type=dish.veg_type,
                dish_jain_friendly=dish.jain_friendly,
                dish_allergens=dish.allergens,
                restaurant_is_open=restaurant.is_open,
                user_city=profile.city,
                restaurant_city=restaurant.city,
            )
            if not eligibility.eligible:
                raise PolicyViolationError(
                    code=eligibility.reason_codes[0],
                    message=(
                        f"Dish '{dish.id}' violates policy restrictions: "
                        f"{', '.join(eligibility.reason_codes)}."
                    ),
                    reason_codes=eligibility.reason_codes,
                    declared_allergen_conflicts=eligibility.declared_allergen_conflicts,
                    unverifiable_allergens=eligibility.unverifiable_allergens,
                    allergen_note=eligibility.allergen_note,
                )

            if item.unit_price_paise != dish.price_paise:
                item.unit_price_paise = dish.price_paise
                item.updated_at = current_time
                prices_updated = True

            line_total_paise = calculate_line_total_paise(dish.price_paise, item.quantity)
            subtotal_paise += line_total_paise
            prep_times.append(dish.prep_minutes)
            snapshot.append(
                {
                    "dish_id": dish.id,
                    "name": dish.name,
                    "quantity": item.quantity,
                    "unit_price_paise": dish.price_paise,
                    "line_total_paise": line_total_paise,
                }
            )

        if prices_updated:
            cart.version += 1
            cart.updated_at = current_time

        budget_result = evaluate_budget(
            subtotal_paise,
            explicit_limit_paise=explicit_limit_paise,
            explicit_limit_mode=explicit_limit_mode,
            profile_budget_paise=profile.budget_paise,
        )
        if not budget_result.within_explicit_limit:
            raise PolicyViolationError(
                code="EXPLICIT_BUDGET_EXCEEDED",
                message="Order subtotal exceeds the explicit spending limit.",
                reason_codes=("EXPLICIT_BUDGET_EXCEEDED",),
            )

        required_acks = derive_required_acknowledgements(budget_result)
        ack_flags = build_acknowledged_flags(
            acknowledge_budget_exceeded=acknowledge_budget_exceeded,
            acknowledge_high_value=acknowledge_high_value,
        )
        missing_acks = find_missing_acknowledgements(required_acks, ack_flags)
        eta_minutes = calculate_cart_eta_minutes(
            prep_times,
            restaurant.lat,
            restaurant.lng,
            profile.lat,
            profile.lng,
        )

        confirmation = Confirmation(
            id=uuid.uuid4(),
            user_id=user.user_id,
            cart_id=cart.id,
            cart_version=cart.version,
            profile_version=profile.version,
            restaurant_id=restaurant.id,
            items_snapshot=snapshot,
            subtotal_paise=subtotal_paise,
            eta_minutes=eta_minutes,
            required_acknowledgements=required_acks,
            acknowledged_flags=ack_flags,
            created_at=current_time,
            expires_at=current_time + timedelta(seconds=ttl_seconds),
            consumed_at=None,
        )
        session.add(confirmation)
        await session.flush()

        return OrderPreviewResponse(
            confirmation_id=confirmation.id,
            expires_at=confirmation.expires_at,
            cart_version=confirmation.cart_version,
            profile_version=confirmation.profile_version,
            restaurant=CartRestaurantInfo(
                id=restaurant.id,
                name=restaurant.name,
                city=restaurant.city,
                is_open=restaurant.is_open,
            ),
            items=_snapshot_to_line_items(snapshot),
            subtotal_paise=subtotal_paise,
            subtotal_inr=paise_to_inr(subtotal_paise),
            eta_minutes=eta_minutes,
            required_acknowledgements=required_acks,
            acknowledged=ack_flags,
            missing_acknowledgements=missing_acks,
            orderable=len(missing_acks) == 0,
        )


async def place_order(
    session: AsyncSession,
    user: AuthenticatedUser,
    confirmation_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> OrderResponse:
    """Atomically lock, revalidate, consume a confirmation, create the order, and clear cart."""
    current_time = now if now is not None else datetime.now(UTC)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=UTC)

    try:
        async with session.begin():
            # 1. Lock user's cart and verify it is non-empty.
            cart = (
                await session.execute(
                    select(Cart).where(Cart.user_id == user.user_id).with_for_update()
                )
            ).scalar_one_or_none()

            # 2. Lock confirmation and verify ownership, reuse, and expiry.
            confirmation = (
                await session.execute(
                    select(Confirmation).where(Confirmation.id == confirmation_id).with_for_update()
                )
            ).scalar_one_or_none()
            if confirmation is None or confirmation.user_id != user.user_id:
                raise ConfirmationInvalidError()
            if confirmation.consumed_at is not None:
                raise ConfirmationAlreadyUsedError()
            if is_confirmation_expired(confirmation.expires_at, current_time):
                raise ConfirmationExpiredError()

            if cart is None or cart.restaurant_id is None:
                raise CartEmptyError()

            cart_items = (
                (
                    await session.execute(
                        select(CartItem)
                        .where(CartItem.cart_id == cart.id)
                        .order_by(CartItem.dish_id)
                    )
                )
                .scalars()
                .all()
            )
            if not cart_items:
                raise CartEmptyError()

            if (
                confirmation.cart_id != cart.id
                or confirmation.restaurant_id != cart.restaurant_id
                or confirmation.cart_version != cart.version
            ):
                raise ConfirmationStaleError(
                    "Cart changed after preview. Please preview your order again."
                )

            profile = await session.get(Profile, user.user_id)
            if profile is None or confirmation.profile_version != profile.version:
                raise ConfirmationStaleError(
                    "Profile changed after preview. Please preview your order again."
                )

            # 3. Validate snapshot & re-check every item against current catalogue and policies.
            snapshot_items = validate_items_snapshot(confirmation.items_snapshot)
            cart_qty_map = {item.dish_id: item.quantity for item in cart_items}
            snap_qty_map = {line["dish_id"]: line["quantity"] for line in snapshot_items}
            if cart_qty_map != snap_qty_map:
                raise ConfirmationStaleError("Cart items no longer match the preview snapshot.")

            restaurant = await session.get(Restaurant, confirmation.restaurant_id)
            if restaurant is None or not restaurant.is_open:
                raise RestaurantClosedError(confirmation.restaurant_id)

            dish_ids = [line["dish_id"] for line in snapshot_items]
            dishes = (
                (await session.execute(select(Dish).where(Dish.id.in_(dish_ids)))).scalars().all()
            )
            dish_map = {dish.id: dish for dish in dishes}

            recomputed_subtotal = 0
            for line in snapshot_items:
                dish = dish_map.get(line["dish_id"])
                if dish is None or dish.restaurant_id != restaurant.id:
                    raise DishNotFoundError(line["dish_id"])
                if dish.price_paise != line["unit_price_paise"]:
                    raise PricesChangedError()

                eligibility = evaluate_dish_eligibility(
                    user_diet=profile.diet,
                    user_allergens=profile.allergens,
                    dish_veg_type=dish.veg_type,
                    dish_jain_friendly=dish.jain_friendly,
                    dish_allergens=dish.allergens,
                    restaurant_is_open=restaurant.is_open,
                    user_city=profile.city,
                    restaurant_city=restaurant.city,
                )
                if not eligibility.eligible:
                    raise PolicyViolationError(
                        code=eligibility.reason_codes[0],
                        message=(
                            f"Dish '{dish.id}' is no longer eligible: "
                            f"{', '.join(eligibility.reason_codes)}."
                        ),
                        reason_codes=eligibility.reason_codes,
                        declared_allergen_conflicts=eligibility.declared_allergen_conflicts,
                        unverifiable_allergens=eligibility.unverifiable_allergens,
                        allergen_note=eligibility.allergen_note,
                    )

                recomputed_subtotal += calculate_line_total_paise(
                    dish.price_paise,
                    line["quantity"],
                )

            # 4. Recompute authoritative subtotal and verify snapshot integrity.
            if recomputed_subtotal != confirmation.subtotal_paise:
                raise PricesChangedError()

            # 5. Enforce all required budget / high-value acknowledgements.
            budget_result = evaluate_budget(
                recomputed_subtotal,
                profile_budget_paise=profile.budget_paise,
            )
            required_acks = list(
                dict.fromkeys(
                    [
                        *confirmation.required_acknowledgements,
                        *derive_required_acknowledgements(budget_result),
                    ]
                )
            )
            missing_acks = find_missing_acknowledgements(
                required_acks,
                confirmation.acknowledged_flags,
            )
            if missing_acks:
                raise AcknowledgementRequiredError(missing_acks)

            # 6. Create order, consume confirmation, clear cart items, reset restaurant, bump ver.
            order = Order(
                id=uuid.uuid4(),
                user_id=user.user_id,
                restaurant_id=restaurant.id,
                confirmation_id=confirmation.id,
                items_snapshot=snapshot_items,
                subtotal_paise=recomputed_subtotal,
                total_paise=recomputed_subtotal,
                status="PLACED",
                placed_at=current_time,
                eta_minutes=confirmation.eta_minutes,
            )
            session.add(order)
            confirmation.consumed_at = current_time
            for item in cart_items:
                await session.delete(item)
            cart.restaurant_id = None
            cart.version += 1
            cart.updated_at = current_time
            await session.flush()
            session.add(
                OrderEvent(
                    id=uuid.uuid4(),
                    order_id=order.id,
                    old_status=None,
                    new_status="PLACED",
                    occurred_at=current_time,
                )
            )
            await session.flush()

            return OrderResponse(
                id=order.id,
                confirmation_id=order.confirmation_id,
                restaurant_id=order.restaurant_id,
                status=order.status,
                placed_at=order.placed_at,
                eta_minutes=order.eta_minutes,
                items=_snapshot_to_line_items(snapshot_items),
                subtotal_paise=order.subtotal_paise,
                total_paise=order.total_paise,
                subtotal_inr=paise_to_inr(order.subtotal_paise),
                total_inr=paise_to_inr(order.total_paise),
            )
    except IntegrityError as exc:
        if "uq_orders_confirmation_id" in str(exc):
            raise ConfirmationAlreadyUsedError() from None
        raise


async def _advance_order_locked(
    session: AsyncSession,
    order: Order,
    current_time: datetime,
    simulator_config: OrderSimulatorConfig | None,
    *,
    has_events: bool | None = None,
) -> OrderProgression:
    """Lazily materialize simulated status transitions onto a FOR UPDATE-locked Order.

    For pre-T04D PLACED orders with zero event rows, inserts a synthetic PLACED
    event once before recording any subsequent simulated transitions.
    """
    if has_events is None:
        existing_event_id = (
            await session.execute(
                select(OrderEvent.id).where(OrderEvent.order_id == order.id).limit(1)
            )
        ).scalar_one_or_none()
        has_events = existing_event_id is not None

    wrote = False
    if not has_events and order.status == "PLACED":
        session.add(
            OrderEvent(
                id=uuid.uuid4(),
                order_id=order.id,
                old_status=None,
                new_status="PLACED",
                occurred_at=_ensure_utc(order.placed_at),
            )
        )
        wrote = True

    progression = compute_order_progression(
        order.status,
        order.placed_at,
        order.eta_minutes,
        current_time,
        config=simulator_config,
    )
    if progression.status != order.status:
        order.status = progression.status
        for old_status, new_status, occurred_at in progression.transitions:
            session.add(
                OrderEvent(
                    id=uuid.uuid4(),
                    order_id=order.id,
                    old_status=old_status,
                    new_status=new_status,
                    occurred_at=occurred_at,
                )
            )
        wrote = True

    if wrote:
        await session.flush()

    return progression


async def _build_order_tracking_response(
    session: AsyncSession,
    order: Order,
    restaurant: Restaurant,
    progression: OrderProgression,
) -> OrderTrackingResponse:
    snapshot_items = validate_items_snapshot(order.items_snapshot)
    events = (
        (
            await session.execute(
                select(OrderEvent)
                .where(OrderEvent.order_id == order.id)
                .order_by(OrderEvent.occurred_at, OrderEvent.id)
            )
        )
        .scalars()
        .all()
    )
    return OrderTrackingResponse(
        id=order.id,
        status=order.status,
        placed_at=order.placed_at,
        eta_minutes=order.eta_minutes,
        items=_snapshot_to_line_items(snapshot_items),
        subtotal_paise=order.subtotal_paise,
        total_paise=order.total_paise,
        subtotal_inr=paise_to_inr(order.subtotal_paise),
        total_inr=paise_to_inr(order.total_paise),
        restaurant=CartRestaurantInfo(
            id=restaurant.id,
            name=restaurant.name,
            city=restaurant.city,
            is_open=restaurant.is_open,
        ),
        next_status=progression.next_status,
        estimated_minutes_to_next=progression.estimated_minutes_to_next,
        events=[
            OrderEventItem(
                id=event.id,
                old_status=event.old_status,
                new_status=event.new_status,
                occurred_at=event.occurred_at,
            )
            for event in events
        ],
    )


async def track_order(
    session: AsyncSession,
    user: AuthenticatedUser,
    order_id: uuid.UUID,
    *,
    simulator_config: OrderSimulatorConfig | None = None,
    now: datetime | None = None,
) -> OrderTrackingResponse:
    """Verify ownership, lazily advance order status, and return tracking details."""
    current_time = _ensure_utc(now if now is not None else datetime.now(UTC))

    async with session.begin():
        order = (
            await session.execute(select(Order).where(Order.id == order_id).with_for_update())
        ).scalar_one_or_none()
        if order is None or order.user_id != user.user_id:
            raise OrderNotFoundError(order_id)

        progression = await _advance_order_locked(session, order, current_time, simulator_config)
        restaurant = await session.get(Restaurant, order.restaurant_id)
        if restaurant is None:
            raise RestaurantNotFoundError(order.restaurant_id)

        return await _build_order_tracking_response(session, order, restaurant, progression)


async def list_orders(
    session: AsyncSession,
    user: AuthenticatedUser,
    *,
    simulator_config: OrderSimulatorConfig | None = None,
    now: datetime | None = None,
) -> OrderListResponse:
    """Return the authenticated user's own orders newest first after lazy status advancement."""
    current_time = _ensure_utc(now if now is not None else datetime.now(UTC))

    async with session.begin():
        orders = (
            (
                await session.execute(
                    select(Order)
                    .where(Order.user_id == user.user_id)
                    .order_by(Order.id)
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        if not orders:
            return OrderListResponse(orders=[], total=0)

        order_ids = [order.id for order in orders]
        orders_with_events = set(
            (
                await session.execute(
                    select(OrderEvent.order_id).where(OrderEvent.order_id.in_(order_ids)).distinct()
                )
            )
            .scalars()
            .all()
        )
        restaurant_ids = list({order.restaurant_id for order in orders})
        restaurants = (
            (await session.execute(select(Restaurant).where(Restaurant.id.in_(restaurant_ids))))
            .scalars()
            .all()
        )
        restaurant_map = {restaurant.id: restaurant for restaurant in restaurants}

        for order in orders:
            await _advance_order_locked(
                session,
                order,
                current_time,
                simulator_config,
                has_events=order.id in orders_with_events,
            )

        sorted_orders = sorted(
            orders,
            key=lambda order: (_ensure_utc(order.placed_at), order.id),
            reverse=True,
        )
        summaries: list[OrderSummaryItem] = []
        for order in sorted_orders:
            snapshot_items = validate_items_snapshot(order.items_snapshot)
            restaurant = restaurant_map.get(order.restaurant_id)
            restaurant_name = restaurant.name if restaurant is not None else order.restaurant_id
            summaries.append(
                OrderSummaryItem(
                    id=order.id,
                    restaurant_id=order.restaurant_id,
                    restaurant_name=restaurant_name,
                    status=order.status,
                    placed_at=order.placed_at,
                    eta_minutes=order.eta_minutes,
                    item_count=sum(int(line["quantity"]) for line in snapshot_items),
                    subtotal_paise=order.subtotal_paise,
                    total_paise=order.total_paise,
                    subtotal_inr=paise_to_inr(order.subtotal_paise),
                    total_inr=paise_to_inr(order.total_paise),
                )
            )
        return OrderListResponse(orders=summaries, total=len(summaries))


async def cancel_order(
    session: AsyncSession,
    user: AuthenticatedUser,
    order_id: uuid.UUID,
    *,
    simulator_config: OrderSimulatorConfig | None = None,
    now: datetime | None = None,
) -> OrderTrackingResponse:
    """Atomically advance status, enforce cancellation window, cancel, and append event."""
    current_time = _ensure_utc(now if now is not None else datetime.now(UTC))

    async with session.begin():
        order = (
            await session.execute(select(Order).where(Order.id == order_id).with_for_update())
        ).scalar_one_or_none()
        if order is None or order.user_id != user.user_id:
            raise OrderNotFoundError(order_id)

        await _advance_order_locked(session, order, current_time, simulator_config)
        evaluate_cancellation_status(order.status)

        old_status = order.status
        order.status = "CANCELLED"
        session.add(
            OrderEvent(
                id=uuid.uuid4(),
                order_id=order.id,
                old_status=old_status,
                new_status="CANCELLED",
                occurred_at=current_time,
            )
        )
        await session.flush()

        restaurant = await session.get(Restaurant, order.restaurant_id)
        if restaurant is None:
            raise RestaurantNotFoundError(order.restaurant_id)

        terminal_progression = OrderProgression(
            status="CANCELLED",
            transitions=(),
            next_status=None,
            estimated_minutes_to_next=None,
        )
        return await _build_order_tracking_response(
            session,
            order,
            restaurant,
            terminal_progression,
        )
