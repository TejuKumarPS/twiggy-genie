"""Focused tests for backend configuration and the /health endpoint."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import PROJECT_ROOT, ROOT_ENV_FILE, Settings
from app.main import APP_TITLE, create_app


def test_create_app_returns_fastapi_instance() -> None:
    settings = Settings(_env_file=None)
    application = create_app(settings=settings)

    assert isinstance(application, FastAPI)
    assert application.title == APP_TITLE
    assert application.state.settings is settings


def test_health_endpoint_contract() -> None:
    application = create_app(settings=Settings(_env_file=None))

    with TestClient(application) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "twiggy-genie",
    }


def test_health_endpoint_ignores_missing_external_credentials(monkeypatch) -> None:
    for var in ("DATABASE_URL", "POSTGRES_PASSWORD", "GROQ_API_KEY", "GROQ_MODEL"):
        monkeypatch.delenv(var, raising=False)

    application = create_app(settings=Settings(_env_file=None))

    with TestClient(application) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert set(response.json().keys()) == {"status", "service"}


def test_settings_initialize_cleanly_without_external_credentials(monkeypatch) -> None:
    for var in ("APP_ENV", "API_HOST", "API_PORT", "LOG_LEVEL", "DATABASE_URL", "GROQ_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    settings = Settings(_env_file=None)

    assert settings.app_env == "development"
    assert settings.api_host == "127.0.0.1"
    assert settings.api_port == 8000
    assert settings.log_level == "INFO"


def test_root_env_file_path_is_resolved_from_project_root() -> None:
    expected_root = Path(__file__).resolve().parents[2]
    assert expected_root == PROJECT_ROOT
    assert expected_root / ".env" == ROOT_ENV_FILE
    assert ROOT_ENV_FILE.is_absolute()


def test_env_vars_override_dotenv_defaults(tmp_path: Path, monkeypatch) -> None:
    dotenv_path = tmp_path / ".env"
    dotenv_path.write_text(
        "APP_ENV=staging\nAPI_PORT=8100\nLOG_LEVEL=WARNING\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("API_PORT", "9001")
    monkeypatch.delenv("LOG_LEVEL", raising=False)

    settings = Settings(_env_file=dotenv_path)

    assert settings.app_env == "staging"
    assert settings.api_port == 9001
    assert settings.log_level == "WARNING"
