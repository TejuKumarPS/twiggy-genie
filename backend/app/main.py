"""FastAPI application factory for Twiggy Genie."""

from __future__ import annotations

from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel

from app.config import Settings, get_settings

APP_TITLE = "Twiggy Genie Commerce API"
SERVICE_NAME = "twiggy-genie"


class HealthResponse(BaseModel):
    """Public liveness response independent of external services."""

    status: Literal["ok"]
    service: str


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    resolved_settings = settings if settings is not None else get_settings()

    application = FastAPI(title=APP_TITLE)
    application.state.settings = resolved_settings

    @application.get("/health", response_model=HealthResponse, tags=["health"])
    def health_check() -> HealthResponse:
        return HealthResponse(status="ok", service=SERVICE_NAME)

    return application


app = create_app()
