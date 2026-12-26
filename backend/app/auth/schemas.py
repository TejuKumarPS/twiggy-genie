"""Pydantic schemas and input normalization for evaluation tokens and auth context."""

from __future__ import annotations

import re
import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from app.config import MAX_BUDGET_INR
from app.policies.allergens import ALLERGEN_ALIASES, normalize_allergen, normalize_allergens

DietType = Literal["veg", "jain", "eggetarian", "nonveg"]
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

__all__ = [
    "ALLERGEN_ALIASES",
    "AuthSessionResponse",
    "AuthenticatedUser",
    "DietType",
    "EvalTokenRequest",
    "EvalTokenResponse",
    "LoginRequest",
    "ProfileResponse",
    "ProfileUpdateRequest",
    "SignupRequest",
    "UserAccountResponse",
    "normalize_allergen",
    "normalize_allergens",
]


def _normalize_email(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("email must be a string.")
    cleaned = value.strip().lower()
    if not cleaned or not _EMAIL_RE.match(cleaned) or len(cleaned) > 254:
        raise ValueError("email must be a valid email address.")
    return cleaned


def _normalize_city_value(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("city must be a string.")
    cleaned = re.sub(r"\s+", " ", value.strip())
    if not cleaned:
        raise ValueError("city must not be blank.")
    return cleaned


def _normalize_allergen_list_value(value: Any) -> list[str]:
    if not isinstance(value, list):
        raise ValueError("allergens must be a list of strings.")
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("Allergen entries must be non-blank strings.")
    return normalize_allergens(value)


class EvalTokenRequest(BaseModel):
    """Input payload for POST /api/eval/token."""

    model_config = ConfigDict(extra="forbid")

    diet: DietType
    allergens: list[str] = Field(default_factory=list)
    city: str
    budget: Annotated[StrictInt, Field(ge=0, le=MAX_BUDGET_INR)] = 500

    @field_validator("diet", mode="before")
    @classmethod
    def _normalize_diet(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        return value.strip().casefold()

    @field_validator("allergens", mode="before")
    @classmethod
    def _validate_allergen_list(cls, value: Any) -> Any:
        if not isinstance(value, list):
            raise ValueError("allergens must be a list of strings.")
        for item in value:
            if not isinstance(item, str) or not item.strip():
                raise ValueError("Allergen entries must be non-blank strings.")
        return normalize_allergens(value)

    @field_validator("city", mode="before")
    @classmethod
    def _normalize_city(cls, value: Any) -> Any:
        if not isinstance(value, str):
            raise ValueError("city must be a string.")
        cleaned = re.sub(r"\s+", " ", value.strip())
        if not cleaned:
            raise ValueError("city must not be blank.")
        return cleaned


class EvalTokenResponse(BaseModel):
    """Exact external contract returned by POST /api/eval/token."""

    token: str


class AuthenticatedUser(BaseModel):
    """Authenticated user context resolved strictly from server-side session state."""

    model_config = ConfigDict(frozen=True)

    user_id: uuid.UUID
    session_id: uuid.UUID
    is_eval: bool
    diet: DietType
    allergens: list[str]
    city: str
    address: str
    lat: float
    lng: float
    budget_paise: int
    profile_version: int


class SignupRequest(BaseModel):
    """Input payload for POST /api/auth/signup."""

    model_config = ConfigDict(extra="forbid")

    email: str
    password: str = Field(min_length=8, max_length=128)
    display_name: str | None = Field(default=None, max_length=120)
    diet: DietType
    allergens: list[str] = Field(default_factory=list)
    city: str
    budget: Annotated[StrictInt, Field(gt=0, le=MAX_BUDGET_INR)] = 500

    @field_validator("email", mode="before")
    @classmethod
    def _validate_email(cls, value: Any) -> str:
        return _normalize_email(value)

    @field_validator("password", mode="before")
    @classmethod
    def _validate_password_type(cls, value: Any) -> Any:
        if not isinstance(value, str):
            raise ValueError("password must be a string.")
        return value

    @field_validator("display_name", mode="before")
    @classmethod
    def _normalize_display_name(cls, value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("display_name must be a string.")
        cleaned = re.sub(r"\s+", " ", value.strip())
        return cleaned or None

    @field_validator("diet", mode="before")
    @classmethod
    def _normalize_diet(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        return value.strip().casefold()

    @field_validator("allergens", mode="before")
    @classmethod
    def _validate_allergens(cls, value: Any) -> list[str]:
        return _normalize_allergen_list_value(value)

    @field_validator("city", mode="before")
    @classmethod
    def _normalize_city(cls, value: Any) -> str:
        return _normalize_city_value(value)


class LoginRequest(BaseModel):
    """Input payload for POST /api/auth/login."""

    model_config = ConfigDict(extra="forbid")

    email: str
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def _validate_email(cls, value: Any) -> str:
        return _normalize_email(value)

    @field_validator("password", mode="before")
    @classmethod
    def _validate_password_type(cls, value: Any) -> Any:
        if not isinstance(value, str):
            raise ValueError("password must be a string.")
        return value


class ProfileUpdateRequest(BaseModel):
    """Input payload for PUT /api/profile (partial updates allowed)."""

    model_config = ConfigDict(extra="forbid")

    diet: DietType | None = None
    allergens: list[str] | None = None
    city: str | None = None
    budget: Annotated[StrictInt, Field(gt=0, le=MAX_BUDGET_INR)] | None = None

    @field_validator("diet", mode="before")
    @classmethod
    def _normalize_diet(cls, value: Any) -> Any:
        if value is None or not isinstance(value, str):
            return value
        return value.strip().casefold()

    @field_validator("allergens", mode="before")
    @classmethod
    def _validate_allergens(cls, value: Any) -> list[str] | None:
        if value is None:
            return None
        return _normalize_allergen_list_value(value)

    @field_validator("city", mode="before")
    @classmethod
    def _normalize_city(cls, value: Any) -> str | None:
        if value is None:
            return None
        return _normalize_city_value(value)


class ProfileResponse(BaseModel):
    """Public profile summary returned by account and profile endpoints (INR rupees)."""

    model_config = ConfigDict(frozen=True)

    diet: DietType
    allergens: list[str]
    city: str
    address: str
    lat: float
    lng: float
    budget: int | float
    currency: Literal["INR"] = "INR"
    version: int


class UserAccountResponse(BaseModel):
    """Sanitized user account response (never exposes password_hash or token_hash)."""

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    email: str | None = None
    display_name: str | None = None
    is_eval: bool
    profile: ProfileResponse


class AuthSessionResponse(BaseModel):
    """Response payload for POST /api/auth/signup and POST /api/auth/login."""

    model_config = ConfigDict(frozen=True)

    token: str
    user: UserAccountResponse
