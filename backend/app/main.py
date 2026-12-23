"""FastAPI application factory for Twiggy Genie."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.routes import router as auth_eval_router
from app.commerce.routes import router as commerce_router
from app.config import Settings, get_settings
from app.db import create_db_engine, create_session_factory, dispose_engine

APP_TITLE = "Twiggy Genie Commerce API"
SERVICE_NAME = "twiggy-genie"


class HealthResponse(BaseModel):
    """Public liveness response independent of external services."""

    status: Literal["ok"]
    service: str


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Manage per-application async database engine and session factory lifecycle.

    Leaves database state unset (None) when credentials are not configured so
    credential-free startup and GET /health continue to work. Does not connect
    eagerly, run migrations, or create tables.
    """
    settings: Settings = application.state.settings
    application.state.db_engine = None
    application.state.db_session_factory = None

    engine: AsyncEngine | None = None
    try:
        if settings.has_database_config:
            database_url = settings.get_database_url()
            engine = create_db_engine(database_url)
            application.state.db_engine = engine
            application.state.db_session_factory = create_session_factory(engine)
        yield
    finally:
        application.state.db_session_factory = None
        application.state.db_engine = None
        if engine is not None:
            await dispose_engine(engine)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    resolved_settings = settings if settings is not None else get_settings()

    application = FastAPI(title=APP_TITLE, lifespan=lifespan)
    application.state.settings = resolved_settings
    application.state.db_engine = None
    application.state.db_session_factory = None

    @application.get("/health", response_model=HealthResponse, tags=["health"])
    def health_check() -> HealthResponse:
        return HealthResponse(status="ok", service=SERVICE_NAME)

    application.include_router(auth_eval_router)
    application.include_router(commerce_router)

    return application


app = create_app()
