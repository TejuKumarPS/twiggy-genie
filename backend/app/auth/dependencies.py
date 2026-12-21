"""FastAPI dependencies for request-scoped bearer authentication."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.schemas import AuthenticatedUser
from app.auth.service import (
    AUTH_ERROR_MESSAGE,
    AuthenticationError,
    authenticate_authorization_header,
)
from app.db import get_db_session


async def get_current_user(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthenticatedUser:
    """Authenticate Authorization: Bearer <token> and release the read-only DB transaction."""
    auth_header = request.headers.get("authorization")
    try:
        user = await authenticate_authorization_header(session, auth_header)
    except AuthenticationError:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=AUTH_ERROR_MESSAGE,
            headers={"WWW-Authenticate": "Bearer"},
        ) from None

    # End the read-only auth transaction immediately so downstream handlers
    # (including future LLM/network calls) never hold a DB snapshot or lock.
    await session.rollback()
    return user
