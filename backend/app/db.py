"""Async SQLAlchemy 2.x + Psycopg 3 database infrastructure (no models yet)."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator, Coroutine
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Request
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool, Pool

from app.config import EXPECTED_DB_DRIVER, DatabaseConfigError


class Base(DeclarativeBase):
    """Shared declarative base for future ORM models and Alembic metadata."""


def _validate_driver(database_url: URL | str) -> URL:
    if isinstance(database_url, URL):
        url = database_url
    else:
        try:
            url = make_url(database_url)
        except (ArgumentError, ValueError):
            raise DatabaseConfigError("Provided database URL is invalid.") from None

    if url.drivername != EXPECTED_DB_DRIVER:
        raise DatabaseConfigError(f"Unsupported database driver. Expected '{EXPECTED_DB_DRIVER}'.")
    return url


def create_db_engine(
    database_url: URL | str,
    *,
    echo: bool = False,
    poolclass: type[Pool] | None = None,
) -> AsyncEngine:
    """Create an async SQLAlchemy engine configured for Psycopg 3.

    Parameters are hidden from normal SQLAlchemy error formatting to avoid
    leaking sensitive values into logs. Callers own engine disposal.
    """
    validated_url = _validate_driver(database_url)
    kwargs: dict[str, Any] = {
        "echo": echo,
        "hide_parameters": True,
        "pool_pre_ping": True,
    }
    if poolclass is not None:
        kwargs["poolclass"] = poolclass
        if issubclass(poolclass, NullPool):
            kwargs.pop("pool_pre_ping", None)
    return create_async_engine(validated_url, **kwargs)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Build an async session factory with expire_on_commit disabled."""
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


@asynccontextmanager
async def session_scope(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """Yield an independent AsyncSession with guaranteed rollback on error and close.

    Service-layer code owns explicit commit boundaries; this context manager
    never commits automatically.
    """
    async with session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding an independent request-scoped AsyncSession."""
    session_factory: async_sessionmaker[AsyncSession] | None = getattr(
        request.app.state,
        "db_session_factory",
        None,
    )
    if session_factory is None:
        raise DatabaseConfigError("Database session factory is not initialized on app state.")

    async with session_scope(session_factory) as session:
        yield session


async def dispose_engine(engine: AsyncEngine) -> None:
    """Dispose all pooled database connections cleanly."""
    await engine.dispose()


async def check_db_connection(
    session_factory: async_sessionmaker[AsyncSession],
) -> dict[str, Any]:
    """Run a non-destructive connectivity probe returning non-secret server metadata."""
    async with session_scope(session_factory) as session:
        row = (
            (
                await session.execute(
                    text(
                        "SELECT 1 AS select_one, "
                        "current_database() AS database_name, "
                        "current_setting('server_version_num') AS server_version_num"
                    )
                )
            )
            .mappings()
            .one()
        )

    version_num = int(row["server_version_num"])
    return {
        "select_one": int(row["select_one"]),
        "database": str(row["database_name"]),
        "server_version_num": version_num,
        "major_version": version_num // 10000,
    }


def run_async[T](coro: Coroutine[Any, Any, T]) -> T:
    """Run a coroutine using SelectorEventLoop on Windows for Psycopg 3 async compatibility.

    Uses asyncio.Runner locally without mutating process-global event-loop policy.
    Linux and macOS use standard asyncio.run() unchanged.
    """
    if sys.platform == "win32":
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            return runner.run(coro)
    return asyncio.run(coro)
