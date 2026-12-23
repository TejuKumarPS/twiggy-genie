"""Unit tests for DB config, secret protection, target guard, and FastAPI lifespan."""

from __future__ import annotations

import traceback
from pathlib import Path
from typing import Annotated
from unittest.mock import AsyncMock

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.pool import NullPool

from app import main as main_module
from app.config import DatabaseConfigError, Settings
from app.db import (
    Base,
    create_db_engine,
    create_session_factory,
    dispose_engine,
    get_db_session,
    session_scope,
)
from app.main import create_app
from tests.test_db_integration import (
    UnsafeIntegrationTargetError,
    validate_local_integration_target,
)


def _clear_db_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "POSTGRES_USER",
        "POSTGRES_DB",
        "POSTGRES_PASSWORD",
        "POSTGRES_HOST",
        "POSTGRES_PORT",
        "DATABASE_URL",
    ):
        monkeypatch.delenv(key, raising=False)


def test_app_creation_does_not_require_db_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_db_env(monkeypatch)
    settings = Settings(_env_file=None)
    application = create_app(settings=settings)
    assert application.state.settings is settings
    assert application.state.db_engine is None
    assert application.state.db_session_factory is None


def test_missing_db_config_fails_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_db_env(monkeypatch)
    settings = Settings(_env_file=None)
    with pytest.raises(DatabaseConfigError, match="DATABASE_URL or POSTGRES_PASSWORD"):
        settings.get_database_url()


def test_component_url_construction_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_db_env(monkeypatch)
    settings = Settings(_env_file=None, postgres_password="synthetic-password")

    url = settings.get_database_url()

    assert url.drivername == "postgresql+psycopg"
    assert url.username == "twiggy"
    assert url.host == "127.0.0.1"
    assert url.port == 5434
    assert url.database == "twiggy_genie"
    assert url.password == "synthetic-password"


def test_special_characters_in_password_are_preserved_safely(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    tricky_password = "p@ss:word/1?a#b%20+c space"
    settings = Settings(_env_file=None, postgres_password=tricky_password)

    url = settings.get_database_url()

    assert url.password == tricky_password
    assert tricky_password not in url.render_as_string(hide_password=True)
    assert tricky_password not in repr(url)


def test_explicit_database_url_overrides_components(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_db_env(monkeypatch)
    settings = Settings(
        _env_file=None,
        postgres_user="component_user",
        postgres_password="component_password",
        postgres_db="component_db",
        database_url="postgresql+psycopg://override_user:override_pass@127.0.0.1:5434/override_db",
    )

    url = settings.get_database_url()

    assert url.drivername == "postgresql+psycopg"
    assert url.username == "override_user"
    assert url.database == "override_db"
    assert url.password == "override_pass"


def test_blank_database_url_falls_back_to_components(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "POSTGRES_PASSWORD=synthetic-from-file\nDATABASE_URL=   \n",
        encoding="utf-8",
    )

    settings = Settings(_env_file=dotenv)
    url = settings.get_database_url()

    assert settings.database_url is None
    assert url.database == "twiggy_genie"
    assert url.password == "synthetic-from-file"


def test_unsupported_driver_and_bad_url_rejected_without_leaking_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    secret = "never-echo-this-secret"
    driver_secret = "never_echo_driver_secret"

    for bad_url in (
        f"postgresql+asyncpg://user:{secret}@127.0.0.1:5434/twiggy_genie",
        f"postgresql+psycopg2://user:{secret}@127.0.0.1:5434/twiggy_genie",
        f"sqlite+aiosqlite:///{secret}.db",
        f"custom_{driver_secret}://user:{secret}@127.0.0.1:5434/twiggy_genie",
    ):
        settings = Settings(_env_file=None, database_url=bad_url)
        with pytest.raises(DatabaseConfigError, match="Unsupported database driver") as exc_info:
            settings.get_database_url()
        formatted = "".join(
            traceback.format_exception(type(exc_info.value), exc_info.value, exc_info.tb)
        )
        assert secret not in formatted
        assert driver_secret not in formatted

    for malformed in (
        f"not a url {secret}",
        f"postgresql+psycopg://user:{secret}@127.0.0.1:abc/twiggy_genie",
        f"postgresql+psycopg://user:{secret}@127.0.0.1:/twiggy_genie",
        f"custom-{secret}://user:{secret}@127.0.0.1:5434/twiggy_genie",
    ):
        settings = Settings(_env_file=None, database_url=malformed)
        with pytest.raises(DatabaseConfigError, match="invalid") as exc_info:
            settings.get_database_url()
        formatted = "".join(
            traceback.format_exception(type(exc_info.value), exc_info.value, exc_info.tb)
        )
        assert secret not in formatted

    out_of_range = Settings(
        _env_file=None,
        database_url=f"postgresql+psycopg://user:{secret}@127.0.0.1:99999/twiggy_genie",
    )
    with pytest.raises(DatabaseConfigError, match="port") as exc_info:
        out_of_range.get_database_url()
    assert secret not in str(exc_info.value)


def test_invalid_port_range_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_db_env(monkeypatch)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, postgres_port=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, postgres_port=70000)


def test_secrets_are_hidden_in_settings_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_db_env(monkeypatch)
    pw = "super-secret-synthetic-pw"
    dsn = f"postgresql+psycopg://twiggy:{pw}@127.0.0.1:5434/twiggy_genie"
    settings = Settings(_env_file=None, postgres_password=pw, database_url=dsn)

    assert pw not in repr(settings)
    assert pw not in str(settings)
    assert "**********" in repr(settings)


def test_engine_rejects_unsupported_driver_and_malformed_url() -> None:
    secret = "never-echo-engine-secret"
    driver_secret = "never_echo_engine_driver"
    with pytest.raises(DatabaseConfigError, match="Unsupported database driver") as exc_info:
        create_db_engine(f"custom_{driver_secret}://user:{secret}@127.0.0.1:5434/db")
    assert secret not in str(exc_info.value)
    assert driver_secret not in str(exc_info.value)

    with pytest.raises(DatabaseConfigError, match="invalid") as exc_info:
        create_db_engine(f"postgresql+psycopg://user:{secret}@127.0.0.1:abc/db")
    assert secret not in str(exc_info.value)


async def test_session_scope_rolls_back_on_error_and_closes() -> None:
    fake_session = AsyncMock()
    fake_session.__aenter__.return_value = fake_session
    fake_session.__aexit__.return_value = False

    def fake_factory() -> AsyncMock:
        return fake_session

    with pytest.raises(RuntimeError, match="boom"):
        async with session_scope(fake_factory):  # type: ignore[arg-type]
            raise RuntimeError("boom")

    fake_session.rollback.assert_awaited_once()
    fake_session.commit.assert_not_awaited()
    fake_session.__aexit__.assert_awaited_once()


async def test_engine_creation_is_lazy_uses_nullpool_and_disposes_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    settings = Settings(_env_file=None, postgres_password="synthetic-password")
    engine = create_db_engine(settings.get_database_url(), poolclass=NullPool)
    session_factory = create_session_factory(engine)

    assert isinstance(engine.sync_engine.pool, NullPool)
    assert session_factory.kw["expire_on_commit"] is False
    assert engine.sync_engine.hide_parameters is True
    assert engine.sync_engine.pool is not None
    assert Base.metadata is not None

    await dispose_engine(engine)


def test_lifespan_without_db_credentials_leaves_db_unset_and_health_works(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    application = create_app(settings=Settings(_env_file=None))

    with TestClient(application) as client:
        assert application.state.db_engine is None
        assert application.state.db_session_factory is None
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "service": "twiggy-genie"}

    assert application.state.db_engine is None
    assert application.state.db_session_factory is None


def test_lifespan_initializes_one_reusable_engine_disposes_and_clears_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    disposed_engines: list[object] = []
    created_engines: list[object] = []

    real_create_engine = create_db_engine
    real_dispose_engine = dispose_engine

    def tracked_create_engine(url, **kwargs):
        engine = real_create_engine(url, **kwargs)
        created_engines.append(engine)
        return engine

    async def tracked_dispose_engine(engine) -> None:
        disposed_engines.append(engine)
        await real_dispose_engine(engine)

    monkeypatch.setattr(main_module, "create_db_engine", tracked_create_engine)
    monkeypatch.setattr(main_module, "dispose_engine", tracked_dispose_engine)

    application = create_app(settings=Settings(_env_file=None, postgres_password="synthetic-pw"))
    assert created_engines == []

    with TestClient(application) as client:
        assert len(created_engines) == 1
        assert application.state.db_engine is created_engines[0]
        assert application.state.db_session_factory is not None
        assert client.get("/health").status_code == 200
        assert client.get("/health").status_code == 200
        assert len(created_engines) == 1

    assert disposed_engines == created_engines
    assert application.state.db_engine is None
    assert application.state.db_session_factory is None


def test_lifespan_disposes_engine_if_session_factory_init_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    disposed: list[object] = []
    real_dispose = dispose_engine

    async def tracked_dispose(engine) -> None:
        disposed.append(engine)
        await real_dispose(engine)

    def broken_session_factory(_engine):
        raise RuntimeError("session factory boom")

    monkeypatch.setattr(main_module, "dispose_engine", tracked_dispose)
    monkeypatch.setattr(main_module, "create_session_factory", broken_session_factory)

    application = create_app(settings=Settings(_env_file=None, postgres_password="synthetic-pw"))
    with pytest.raises(RuntimeError, match="session factory boom"), TestClient(application):
        pass

    assert len(disposed) == 1
    assert application.state.db_engine is None
    assert application.state.db_session_factory is None


def test_lifespan_rejects_malformed_database_url_on_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    application = create_app(
        settings=Settings(
            _env_file=None,
            database_url="postgresql+psycopg://user:synthetic-pw@127.0.0.1:abc/twiggy_genie",
        )
    )
    with pytest.raises(DatabaseConfigError, match="invalid"), TestClient(application):
        pass


def test_independent_app_instances_do_not_share_db_resources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    app_a = create_app(settings=Settings(_env_file=None, postgres_password="synthetic-pw-a"))
    app_b = create_app(settings=Settings(_env_file=None, postgres_password="synthetic-pw-b"))

    with TestClient(app_a), TestClient(app_b):
        assert app_a.state.db_engine is not app_b.state.db_engine
        assert app_a.state.db_session_factory is not app_b.state.db_session_factory


def test_health_does_not_call_session_factory_and_get_db_session_is_independent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    created_sessions: list[AsyncMock] = []

    def fake_factory() -> AsyncMock:
        sess = AsyncMock()
        sess.__aenter__.return_value = sess
        sess.__aexit__.return_value = False
        created_sessions.append(sess)
        return sess

    monkeypatch.setattr(main_module, "create_session_factory", lambda _engine: fake_factory)

    application = create_app(settings=Settings(_env_file=None, postgres_password="synthetic-pw"))
    seen_ids: list[int] = []

    @application.get("/__unit_session_check")
    async def _unit_session_check(
        session: Annotated[AsyncSession, Depends(get_db_session)],
    ) -> dict[str, int]:
        seen_ids.append(id(session))
        return {"index": len(seen_ids)}

    with TestClient(application) as client:
        assert client.get("/health").status_code == 200
        assert created_sessions == []

        assert client.get("/__unit_session_check").status_code == 200
        assert client.get("/__unit_session_check").status_code == 200

    assert len(created_sessions) == 2
    assert created_sessions[0] is not created_sessions[1]
    assert len(set(seen_ids)) == 2


def test_integration_target_guard_rejects_unsafe_synthetic_urls() -> None:
    valid = make_url("postgresql+psycopg://twiggy:synthetic@127.0.0.1:5434/twiggy_genie")
    assert validate_local_integration_target(valid) is valid

    valid_localhost = make_url("postgresql+psycopg://twiggy:synthetic@localhost:5434/twiggy_genie")
    assert validate_local_integration_target(valid_localhost) is valid_localhost

    secret = "guard-secret-value"
    unsafe_cases = [
        (f"postgresql+asyncpg://twiggy:{secret}@127.0.0.1:5434/twiggy_genie", "driver"),
        (f"postgresql+psycopg://twiggy:{secret}@example.com:5434/twiggy_genie", "host"),
        (f"postgresql+psycopg://twiggy:{secret}@127.0.0.1:5432/twiggy_genie", "port"),
        (f"postgresql+psycopg://twiggy:{secret}@127.0.0.1:5434/other_db", "database"),
        (
            f"postgresql+psycopg://twiggy:{secret}@127.0.0.1:5434/twiggy_genie?options=-csearch_path=x",
            "query",
        ),
    ]
    for raw, pattern in unsafe_cases:
        with pytest.raises(UnsafeIntegrationTargetError, match=pattern) as exc_info:
            validate_local_integration_target(make_url(raw))
        assert secret not in str(exc_info.value)
