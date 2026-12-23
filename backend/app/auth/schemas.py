"""Pydantic schemas and input normalization for evaluation tokens and auth context."""

from __future__ import annotations

import re
import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from app.config import MAX_BUDGET_INR
from app.policies.allergens import ALLERGEN_ALIASES, normalize_allergen, normalize_allergens

DietType = Literal["veg", "jain", "eggetarian", "nonveg"]

__all__ = [
    "ALLERGEN_ALIASES",
    "AuthenticatedUser",
    "DietType",
    "EvalTokenRequest",
    "EvalTokenResponse",
    "normalize_allergen",
    "normalize_allergens",
]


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
