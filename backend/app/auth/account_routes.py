"""Account authentication and profile editing routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.auth.schemas import (
    AuthenticatedUser,
    AuthSessionResponse,
    LoginRequest,
    ProfileResponse,
    ProfileUpdateRequest,
    SignupRequest,
    UserAccountResponse,
)
from app.auth.service import (
    AUTH_ERROR_MESSAGE,
    AuthenticationError,
    EmailAlreadyRegisteredError,
    InvalidCredentialsError,
    UnsupportedCityError,
    get_user_account,
    login_user,
    logout_session,
    parse_bearer_token,
    signup_user,
    update_user_profile,
)
from app.config import Settings
from app.db import get_db_session

router = APIRouter(prefix="/api", tags=["accounts"])


@router.post(
    "/auth/signup", response_model=AuthSessionResponse, status_code=status.HTTP_201_CREATED
)
async def signup(
    payload: SignupRequest,
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthSessionResponse:
    """Register a real user account, profile, and bearer session."""
    settings: Settings = request.app.state.settings
    try:
        account, raw_token = await signup_user(
            session,
            email=payload.email,
            password=payload.password,
            display_name=payload.display_name,
            diet=payload.diet,
            allergens=payload.allergens,
            city=payload.city,
            budget_inr=payload.budget,
            ttl_seconds=settings.eval_token_ttl_seconds,
        )
    except EmailAlreadyRegisteredError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "EMAIL_ALREADY_REGISTERED",
                "message": "An account with this email address already exists.",
            },
        ) from None
    except UnsupportedCityError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None

    response.headers["Cache-Control"] = "no-store"
    return AuthSessionResponse(token=raw_token, user=account)


@router.post("/auth/login", response_model=AuthSessionResponse, status_code=status.HTTP_200_OK)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthSessionResponse:
    """Authenticate email + password and issue a fresh opaque bearer session."""
    settings: Settings = request.app.state.settings
    try:
        account, raw_token = await login_user(
            session,
            email=payload.email,
            password=payload.password,
            ttl_seconds=settings.eval_token_ttl_seconds,
        )
    except InvalidCredentialsError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "INVALID_CREDENTIALS",
                "message": "Invalid email or password.",
            },
            headers={"WWW-Authenticate": "Bearer"},
        ) from None

    response.headers["Cache-Control"] = "no-store"
    return AuthSessionResponse(token=raw_token, user=account)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """Revoke the caller's active bearer session."""
    del user
    try:
        raw_token = parse_bearer_token(request.headers.get("authorization"))
    except AuthenticationError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=AUTH_ERROR_MESSAGE,
            headers={"WWW-Authenticate": "Bearer"},
        ) from None

    await logout_session(session, raw_token=raw_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/auth/me", response_model=UserAccountResponse, status_code=status.HTTP_200_OK)
async def get_me(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> UserAccountResponse:
    """Return the authenticated user's account and current profile."""
    try:
        return await get_user_account(session, user_id=user.user_id)
    except AuthenticationError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=AUTH_ERROR_MESSAGE,
            headers={"WWW-Authenticate": "Bearer"},
        ) from None


@router.put("/profile", response_model=ProfileResponse, status_code=status.HTTP_200_OK)
async def put_profile(
    payload: ProfileUpdateRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProfileResponse:
    """Update profile preferences, bumping profile version when any value changes."""
    try:
        return await update_user_profile(
            session,
            user=user,
            diet=payload.diet,
            allergens=payload.allergens,
            city=payload.city,
            budget_inr=payload.budget,
        )
    except UnsupportedCityError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    except AuthenticationError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=AUTH_ERROR_MESSAGE,
            headers={"WWW-Authenticate": "Bearer"},
        ) from None
