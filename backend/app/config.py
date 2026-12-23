"""Application settings resolved cleanly from process environment and root .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ROOT_ENV_FILE = PROJECT_ROOT / ".env"
EXPECTED_DB_DRIVER = "postgresql+psycopg"
# Max INR rupees whose paise representation (budget * 100) fits in PostgreSQL INTEGER.
MAX_BUDGET_INR = 21_474_836

AppEnv = Literal["development", "test", "staging", "production"]
LLMProvider = Literal["groq", "gemini", "openrouter"]


class DatabaseConfigError(ValueError):
    """Raised when database configuration is missing, malformed, or unsupported."""


def _blank_to_none(value: Any) -> Any:
    if isinstance(value, str) and not value.strip():
        return None
    return value


class Settings(BaseSettings):
    """Application settings loaded from process env and optional repository-root .env.

    Process environment variables take precedence over dotenv values. Database
    credentials are optional at initialization time so app creation and /health
    remain completely independent of external services.
    """

    model_config = SettingsConfigDict(
        env_file=ROOT_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: AppEnv = "development"
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    log_level: str = "INFO"

    postgres_user: str = "twiggy"
    postgres_db: str = "twiggy_genie"
    postgres_password: SecretStr | None = None
    postgres_host: str = "127.0.0.1"
    postgres_port: int = Field(default=5434, ge=1, le=65535)
    database_url: SecretStr | None = None

    eval_token_ttl_seconds: int = Field(default=86400, ge=60)
    default_eval_budget_inr: int = Field(default=500, ge=0, le=MAX_BUDGET_INR)
    confirmation_ttl_seconds: int = Field(default=300, ge=10)

    mcp_path: str = "/mcp"
    mcp_allowed_hosts: str = "127.0.0.1:*,localhost:*,[::1]:*"
    mcp_allowed_origins: str = "http://127.0.0.1:*,http://localhost:*,http://[::1]:*"

    llm_provider: LLMProvider = "groq"
    llm_provider_fallback: LLMProvider | None = None
    groq_api_key: SecretStr | None = None
    groq_model: str | None = None
    gemini_api_key: SecretStr | None = None
    gemini_model: str | None = None
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    openrouter_api_key: SecretStr | None = None
    openrouter_model: str | None = None
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    app_url: str | None = None
    app_title: str | None = None
    agent_max_model_rounds: int = Field(default=8, ge=1, le=20)
    agent_max_tool_calls_per_turn: int = Field(default=8, ge=1, le=40)
    agent_history_message_limit: int = Field(default=12, ge=2, le=100)
    agent_conversation_ttl_seconds: int = Field(default=3600, ge=60)

    order_stage_accepted_fraction: float = Field(default=0.10, gt=0.0, le=1.0)
    order_stage_preparing_fraction: float = Field(default=0.25, gt=0.0, le=1.0)
    order_stage_out_for_delivery_fraction: float = Field(default=0.50, gt=0.0, le=1.0)
    order_stage_delivered_fraction: float = Field(default=1.00, gt=0.0, le=1.0)
    order_stage_accepted_floor_seconds: int = Field(default=10, ge=0)
    order_stage_preparing_floor_seconds: int = Field(default=25, ge=0)
    order_stage_out_for_delivery_floor_seconds: int = Field(default=50, ge=0)
    order_stage_delivered_floor_seconds: int = Field(default=90, ge=0)

    @model_validator(mode="after")
    def _validate_order_stage_thresholds(self) -> Settings:
        fractions = (
            self.order_stage_accepted_fraction,
            self.order_stage_preparing_fraction,
            self.order_stage_out_for_delivery_fraction,
            self.order_stage_delivered_fraction,
        )
        if not (fractions[0] < fractions[1] < fractions[2] < fractions[3]):
            raise ValueError("Order stage fractions must be strictly increasing within (0, 1].")

        floors = (
            self.order_stage_accepted_floor_seconds,
            self.order_stage_preparing_floor_seconds,
            self.order_stage_out_for_delivery_floor_seconds,
            self.order_stage_delivered_floor_seconds,
        )
        if not (floors[0] <= floors[1] <= floors[2] <= floors[3]):
            raise ValueError("Order stage floor seconds must be non-decreasing.")
        return self

    @field_validator(
        "database_url",
        "postgres_password",
        "groq_api_key",
        "groq_model",
        "gemini_api_key",
        "gemini_model",
        "openrouter_api_key",
        "openrouter_model",
        "llm_provider_fallback",
        "app_url",
        "app_title",
        mode="before",
    )
    @classmethod
    def _normalize_blank_secret(cls, value: Any) -> Any:
        return _blank_to_none(value)

    @property
    def has_groq_config(self) -> bool:
        """Return True when both GROQ_API_KEY and GROQ_MODEL are configured."""
        return self.groq_api_key is not None and self.groq_model is not None

    @property
    def has_gemini_config(self) -> bool:
        """Return True when both GEMINI_API_KEY and GEMINI_MODEL are configured."""
        return self.gemini_api_key is not None and self.gemini_model is not None

    @property
    def has_openrouter_config(self) -> bool:
        """Return True when both OPENROUTER_API_KEY and OPENROUTER_MODEL are configured."""
        return self.openrouter_api_key is not None and self.openrouter_model is not None

    def is_provider_configured(self, provider: LLMProvider) -> bool:
        """Return True when the named LLM provider has both API key and model set."""
        if provider == "groq":
            return self.has_groq_config
        if provider == "gemini":
            return self.has_gemini_config
        return self.has_openrouter_config

    @property
    def has_database_config(self) -> bool:
        """Return True when DATABASE_URL or POSTGRES_PASSWORD is configured."""
        return self.database_url is not None or self.postgres_password is not None

    def get_database_url(self) -> URL:
        """Resolve the validated SQLAlchemy PostgreSQL URL without exposing secrets.

        A non-empty DATABASE_URL takes precedence over component settings.
        Otherwise URL.create() safely encodes credentials containing reserved URL
        characters.
        """
        if self.database_url is not None:
            raw_url = self.database_url.get_secret_value().strip()
            try:
                url = make_url(raw_url)
            except (ArgumentError, ValueError):
                raise DatabaseConfigError("Configured DATABASE_URL is invalid.") from None

            if url.drivername != EXPECTED_DB_DRIVER:
                raise DatabaseConfigError(
                    f"Unsupported database driver. Expected '{EXPECTED_DB_DRIVER}'."
                )
            if not url.host or not url.database:
                raise DatabaseConfigError(
                    "Configured DATABASE_URL must include both a host and database name."
                )
            if url.port is not None and not (1 <= url.port <= 65535):
                raise DatabaseConfigError(
                    "Configured DATABASE_URL port must be between 1 and 65535."
                )
            return url

        if self.postgres_password is None:
            raise DatabaseConfigError(
                "Database configuration is incomplete: set DATABASE_URL or POSTGRES_PASSWORD."
            )

        user = self.postgres_user.strip()
        host = self.postgres_host.strip()
        database = self.postgres_db.strip()
        if not user or not host or not database:
            raise DatabaseConfigError(
                "Database configuration is incomplete: "
                "POSTGRES_USER, POSTGRES_HOST, and POSTGRES_DB must be non-empty."
            )

        return URL.create(
            drivername=EXPECTED_DB_DRIVER,
            username=user,
            password=self.postgres_password.get_secret_value(),
            host=host,
            port=self.postgres_port,
            database=database,
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings for the current process."""
    return Settings()
