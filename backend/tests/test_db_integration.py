"""Opt-in integration tests against the local Docker PostgreSQL 16 database.

Run explicitly from backend/:
    uv run python -m pytest -m integration -q

These tests fail loudly if the local Docker PostgreSQL 16 target is unavailable
or misconfigured. They never modify or drop data, and they guard strictly
against unintended drivers, hosts, ports, database names, or query parameters.
"""

from __future__ import annotations

from typing import Annotated

import httpx
import pytest
from fastapi import Depends
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import EXPECTED_DB_DRIVER, get_settings
from app.db import (
    check_db_connection,
    create_db_engine,
    create_session_factory,
    dispose_engine,
    get_db_session,
    run_async,
    session_scope,
)
from app.main import app as production_app
from app.main import create_app

ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
EXPECTED_PORT = 5433
EXPECTED_DATABASE = "twiggy_genie"
EXPECTED_MAJOR_VERSION = 16


class UnsafeIntegrationTargetError(RuntimeError):
    """Raised before connecting if the database target violates local T02B guards."""


def validate_local_integration_target(url: URL) -> URL:
    """Validate the configured URL strictly against the approved local PG16 target."""
    if url.drivername != EXPECTED_DB_DRIVER:
        raise UnsafeIntegrationTargetError(
            f"Refusing integration probe: expected driver '{EXPECTED_DB_DRIVER}'."
        )
    if url.host not in ALLOWED_HOSTS:
        raise UnsafeIntegrationTargetError("Refusing integration probe against non-local host.")
    if url.port != EXPECTED_PORT:
        raise UnsafeIntegrationTargetError(
            f"Refusing integration probe against unexpected port; expected {EXPECTED_PORT}."
        )
    if url.database != EXPECTED_DATABASE:
        raise UnsafeIntegrationTargetError(
            "Refusing integration probe against unexpected database; "
            f"expected '{EXPECTED_DATABASE}'."
        )
    if url.query:
        raise UnsafeIntegrationTargetError(
            "Refusing integration probe when URL query parameters are present."
        )
    return url


def _get_guarded_local_url() -> URL:
    return validate_local_integration_target(get_settings().get_database_url())


@pytest.mark.integration
def test_postgres_16_connectivity_and_independent_sessions() -> None:
    """Verify SELECT 1, PG 16 version, target DB, second session, and clean disposal."""
    url = _get_guarded_local_url()

    async def _probe() -> None:
        engine = create_db_engine(url)
        try:
            session_factory = create_session_factory(engine)

            first = await check_db_connection(session_factory)
            assert first["select_one"] == 1
            assert first["database"] == EXPECTED_DATABASE
            assert first["major_version"] == EXPECTED_MAJOR_VERSION

            async with session_scope(session_factory) as session:
                val = (await session.execute(text("SELECT 1"))).scalar_one()
                assert val == 1
        finally:
            await dispose_engine(engine)

    run_async(_probe())


@pytest.mark.integration
def test_app_lifespan_and_get_db_session_against_postgres_16() -> None:
    """Verify create_app() lifespan and Depends(get_db_session) against real PG16."""
    _get_guarded_local_url()
    test_route = "/__test_db_session"

    async def _exercise() -> None:
        test_app = create_app(settings=get_settings())
        observed_sessions: list[AsyncSession] = []

        @test_app.get(test_route)
        async def _probe_route(
            session: Annotated[AsyncSession, Depends(get_db_session)],
        ) -> dict[str, int | str]:
            observed_sessions.append(session)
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
                "major_version": version_num // 10000,
            }

        assert test_route not in {route.path for route in production_app.routes}

        async with test_app.router.lifespan_context(test_app):
            assert test_app.state.db_engine is not None
            assert test_app.state.db_session_factory is not None

            transport = httpx.ASGITransport(app=test_app)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as client:
                health = await client.get("/health")
                assert health.status_code == 200
                assert health.json() == {"status": "ok", "service": "twiggy-genie"}

                first = await client.get(test_route)
                second = await client.get(test_route)

                assert first.status_code == 200
                assert second.status_code == 200
                expected_payload = {
                    "select_one": 1,
                    "database": EXPECTED_DATABASE,
                    "major_version": EXPECTED_MAJOR_VERSION,
                }
                assert first.json() == expected_payload
                assert second.json() == expected_payload

        assert len(observed_sessions) == 2
        assert observed_sessions[0] is not observed_sessions[1]
        assert test_app.state.db_engine is None
        assert test_app.state.db_session_factory is None

    run_async(_exercise())
