"""Authenticated REST routes for catalogue discovery and single-restaurant cart."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.auth.schemas import AuthenticatedUser
from app.commerce.schemas import (
    AddToCartRequest,
    CartView,
    MenuResponse,
    SearchRestaurantsResponse,
)
from app.commerce.services import (
    CommerceError,
    add_to_cart,
    get_menu,
    search_restaurants,
    view_cart,
)
from app.db import get_db_session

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
