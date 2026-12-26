"""FastAPI application factory for Twiggy Genie."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.routing import Route

from app.agent.routes import router as agent_router
from app.agent.state import ConversationStore
from app.auth.account_routes import router as auth_account_router
from app.auth.routes import router as auth_eval_router
from app.commerce.routes import router as commerce_router
from app.config import Settings, get_settings
from app.db import create_db_engine, create_session_factory, dispose_engine
from app.mcp.server import build_mcp_server

APP_TITLE = "Twiggy Genie Commerce API"
SERVICE_NAME = "twiggy-genie"


class HealthResponse(BaseModel):
    """Public liveness response independent of external services."""

    status: Literal["ok"]
    service: str


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Manage per-application async DB resources and MCP session manager lifecycle.

    Leaves database state unset (None) when credentials are not configured so
    credential-free startup and GET /health continue to work. Does not connect
    eagerly, run migrations, or create tables.
    """
    settings: Settings = application.state.settings
    mcp_session_manager: StreamableHTTPSessionManager = application.state.mcp_session_manager
    application.state.db_engine = None
    application.state.db_session_factory = None

    engine: AsyncEngine | None = None
    try:
        if settings.has_database_config:
            database_url = settings.get_database_url()
            engine = create_db_engine(database_url)
            application.state.db_engine = engine
            application.state.db_session_factory = create_session_factory(engine)
        async with mcp_session_manager.run():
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
    application.include_router(auth_account_router)
    application.include_router(commerce_router)
    application.include_router(agent_router)

    application.state.conversation_store = ConversationStore(
        ttl_seconds=resolved_settings.agent_conversation_ttl_seconds,
        history_limit=resolved_settings.agent_history_message_limit,
    )
    application.state.agent_llm_client = None

    mcp_server, mcp_session_manager, mcp_asgi_app = build_mcp_server(application)
    application.state.mcp_server = mcp_server
    application.state.mcp_session_manager = mcp_session_manager
    # Mount directly via Route so POST/GET/DELETE hit exact /mcp (no /mcp/mcp or 307 redirect).
    application.router.routes.append(
        Route(resolved_settings.mcp_path, endpoint=mcp_asgi_app, include_in_schema=False)
    )

    return application


app = create_app()
