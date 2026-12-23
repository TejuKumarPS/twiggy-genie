"""Authenticated REST routes for catalogue discovery, cart editing, and checkout."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.auth.schemas import AuthenticatedUser
from app.commerce.schemas import (
    AddToCartRequest,
    CartView,
    MenuResponse,
    OrderListResponse,
    OrderPreviewResponse,
    OrderResponse,
    OrderTrackingResponse,
    PlaceOrderRequest,
    PreviewOrderRequest,
    ReplaceCartItemRequest,
    SearchRestaurantsResponse,
    UpdateCartItemRequest,
)
from app.commerce.services import (
    CommerceError,
    OrderSimulatorConfig,
    add_to_cart,
    cancel_order,
    get_menu,
    list_orders,
    place_order,
    preview_order,
    remove_from_cart,
    replace_cart_item,
    search_restaurants,
    track_order,
    update_cart_item,
    view_cart,
)
from app.config import Settings
from app.db import get_db_session
from app.policies import inr_to_paise

router = APIRouter(prefix="/api", tags=["commerce"])


def _to_http_exception(exc: CommerceError) -> HTTPException:
    detail = {"code": exc.code, "message": exc.message, **exc.details}
    return HTTPException(status_code=exc.http_status, detail=detail)


@router.get("/restaurants", response_model=SearchRestaurantsResponse)
async def list_restaurants(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    city: str | None = None,
    cuisine: str | None = None,
    query: str | None = None,
    min_rating: Annotated[float | None, Query(ge=0.0, le=5.0)] = None,
    max_price_band: Annotated[int | None, Query(ge=1, le=4)] = None,
    max_eta_minutes: Annotated[int | None, Query(ge=0)] = None,
    veg_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> SearchRestaurantsResponse:
    """Search restaurants using model-safe projections and user-relative ETA."""
    try:
        result = await search_restaurants(
            session,
            user,
            city=city,
            cuisine=cuisine,
            query=query,
            min_rating=min_rating,
            max_price_band=max_price_band,
            max_eta_minutes=max_eta_minutes,
            veg_only=veg_only,
            limit=limit,
        )
    except CommerceError as exc:
        await session.rollback()
        raise _to_http_exception(exc) from None
    await session.rollback()
    return result


@router.get("/restaurants/{restaurant_id}/menu", response_model=MenuResponse)
async def read_restaurant_menu(
    restaurant_id: str,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MenuResponse:
    """Return a restaurant's menu annotated with the authenticated user's eligibility."""
    try:
        result = await get_menu(session, user, restaurant_id)
    except CommerceError as exc:
        await session.rollback()
        raise _to_http_exception(exc) from None
    await session.rollback()
    return result


@router.get("/cart", response_model=CartView)
async def read_cart(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CartView:
    """Return the authenticated user's current persisted cart."""
    result = await view_cart(session, user)
    await session.rollback()
    return result


@router.post("/cart/items", response_model=CartView)
async def add_cart_item(
    payload: AddToCartRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CartView:
    """Add an eligible dish from a single open restaurant to the authenticated user's cart."""
    try:
        return await add_to_cart(session, user, payload.dish_id, payload.quantity)
    except CommerceError as exc:
        raise _to_http_exception(exc) from None


@router.patch("/cart/items/{dish_id}", response_model=CartView)
async def edit_cart_item(
    dish_id: str,
    payload: UpdateCartItemRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CartView:
    """Update the quantity of an existing item in the authenticated user's cart."""
    try:
        return await update_cart_item(session, user, dish_id, payload.quantity)
    except CommerceError as exc:
        raise _to_http_exception(exc) from None


@router.delete("/cart/items/{dish_id}", response_model=CartView)
async def delete_cart_item(
    dish_id: str,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CartView:
    """Remove an existing item from the authenticated user's cart."""
    try:
        return await remove_from_cart(session, user, dish_id)
    except CommerceError as exc:
        raise _to_http_exception(exc) from None


@router.post("/cart/items/{old_dish_id}/replace", response_model=CartView)
async def swap_cart_item(
    old_dish_id: str,
    payload: ReplaceCartItemRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CartView:
    """Atomically replace an existing cart item after validating the replacement."""
    try:
        return await replace_cart_item(
            session,
            user,
            old_dish_id,
            payload.new_dish_id,
            payload.quantity,
        )
    except CommerceError as exc:
        raise _to_http_exception(exc) from None


@router.post("/orders/preview", response_model=OrderPreviewResponse)
async def create_order_preview(
    payload: PreviewOrderRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> OrderPreviewResponse:
    """Create a version-bound expiring confirmation snapshot from authoritative DB prices."""
    settings: Settings = request.app.state.settings
    explicit_limit_paise = (
        inr_to_paise(payload.explicit_limit_inr) if payload.explicit_limit_inr is not None else None
    )
    try:
        return await preview_order(
            session,
            user,
            acknowledge_budget_exceeded=payload.acknowledge_budget_exceeded,
            acknowledge_high_value=payload.acknowledge_high_value,
            explicit_limit_paise=explicit_limit_paise,
            explicit_limit_mode=payload.explicit_limit_mode,
            ttl_seconds=settings.confirmation_ttl_seconds,
        )
    except CommerceError as exc:
        raise _to_http_exception(exc) from None


@router.post("/orders", response_model=OrderResponse)
async def submit_order(
    payload: PlaceOrderRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> OrderResponse:
    """Atomically place an order using a valid, unconsumed, unexpired confirmation ID."""
    try:
        return await place_order(session, user, payload.confirmation_id)
    except CommerceError as exc:
        raise _to_http_exception(exc) from None


@router.get("/orders", response_model=OrderListResponse)
async def read_orders(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> OrderListResponse:
    """Return the authenticated user's own orders, newest first."""
    settings: Settings = request.app.state.settings
    sim_config = OrderSimulatorConfig.from_settings(settings)
    try:
        return await list_orders(session, user, simulator_config=sim_config)
    except CommerceError as exc:
        raise _to_http_exception(exc) from None


@router.get("/orders/{order_id}", response_model=OrderTrackingResponse)
async def read_order(
    order_id: uuid.UUID,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> OrderTrackingResponse:
    """Advance simulated status and return tracking details for the caller's order."""
    settings: Settings = request.app.state.settings
    sim_config = OrderSimulatorConfig.from_settings(settings)
    try:
        return await track_order(session, user, order_id, simulator_config=sim_config)
    except CommerceError as exc:
        raise _to_http_exception(exc) from None


@router.post("/orders/{order_id}/cancel", response_model=OrderTrackingResponse)
async def cancel_user_order(
    order_id: uuid.UUID,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> OrderTrackingResponse:
    """Cancel an order in PLACED or ACCEPTED state after advancing simulated progression."""
    settings: Settings = request.app.state.settings
    sim_config = OrderSimulatorConfig.from_settings(settings)
    try:
        return await cancel_order(session, user, order_id, simulator_config=sim_config)
    except CommerceError as exc:
        raise _to_http_exception(exc) from None
