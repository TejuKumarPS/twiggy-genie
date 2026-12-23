"""Framework-agnostic catalogue discovery and persistent single-restaurant cart services."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth.schemas import AuthenticatedUser
from app.commerce.models import Cart, CartItem, Dish, Restaurant
from app.commerce.schemas import (
    CartItemView,
    CartRestaurantInfo,
    CartView,
    MenuDishItem,
    MenuResponse,
    MenuRestaurantHeader,
    RestaurantSummary,
    SearchRestaurantsResponse,
    paise_to_inr,
)
from app.policies import (
    MAX_ITEM_QUANTITY,
    calculate_cart_eta_minutes,
    calculate_line_total_paise,
    calculate_travel_minutes,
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


def _distance_and_travel(
    user: AuthenticatedUser,
    restaurant: Restaurant,
) -> tuple[float, int]:
    distance_km = haversine_distance_km(user.lat, user.lng, restaurant.lat, restaurant.lng)
    travel_minutes = calculate_travel_minutes(distance_km)
    return round(distance_km, 2), travel_minutes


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
    limit: int = 50,
) -> SearchRestaurantsResponse:
    """Search restaurants using model-safe projections (omitting raw description).

    Closed restaurants remain discoverable with orderable=False. Text queries
    match restaurant name/cuisine only—never untrusted description text.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or not (1 <= limit <= 200):
        raise CommerceError("INVALID_LIMIT", "limit must be an integer between 1 and 200.")

    effective_city = city.strip() if city and city.strip() else user.city
    stmt = select(Restaurant).where(func.lower(Restaurant.city) == effective_city.casefold())

    if cuisine and cuisine.strip():
        stmt = stmt.where(func.lower(Restaurant.cuisine) == cuisine.strip().casefold())
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= Decimal(str(min_rating)))
    if max_price_band is not None:
        stmt = stmt.where(Restaurant.price_band <= max_price_band)
    if query and query.strip():
        pattern = f"%{query.strip()}%"
        stmt = stmt.where(Restaurant.name.ilike(pattern) | Restaurant.cuisine.ilike(pattern))

    restaurants = (await session.execute(stmt)).scalars().all()
    if not restaurants:
        return SearchRestaurantsResponse(city=effective_city, restaurants=[], total=0)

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
