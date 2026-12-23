"""Typed Pydantic request, response, Constraint Receipt, and trace schemas for /api/chat."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ChatRequest(BaseModel):
    """Input payload for POST /api/chat."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(max_length=4000)
    conversation_id: uuid.UUID | None = None

    @field_validator("message", mode="before")
    @classmethod
    def _validate_message(cls, value: object) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("message must be a non-blank string.")
        return value.strip()


class ToolTraceEntry(BaseModel):
    """Concise operational summary of one MCP tool invocation (no CoT or secrets)."""

    model_config = ConfigDict(frozen=True)

    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    summary: str
    outcome: Literal["ok", "error", "blocked"]
    error_code: str | None = None
    duration_ms: float = Field(ge=0.0)


class PendingConfirmationSummary(BaseModel):
    """Pending confirmation state returned to the caller."""

    model_config = ConfigDict(frozen=True)

    confirmation_id: str
    expires_at: datetime
    required_acknowledgements: list[str] = Field(default_factory=list)
    missing_acknowledgements: list[str] = Field(default_factory=list)
    orderable: bool


class ConstraintReceiptItem(BaseModel):
    """Item line shown inside a Constraint Receipt."""

    model_config = ConfigDict(frozen=True)

    dish_id: str
    name: str
    quantity: int
    unit_price: int | float
    line_total: int | float
    currency: Literal["INR"] = "INR"


class ConstraintReceipt(BaseModel):
    """User-facing Constraint Receipt generated deterministically from preview_order output."""

    model_config = ConfigDict(frozen=True)

    confirmation_id: str
    restaurant_id: str
    restaurant_name: str
    city: str
    items: list[ConstraintReceiptItem]
    subtotal: int | float
    currency: Literal["INR"] = "INR"
    eta_minutes: int
    diet_policy: str
    declared_allergens: list[str]
    allergen_disclaimer: str
    required_acknowledgements: list[str]
    missing_acknowledgements: list[str]
    expires_at: datetime
    orderable: bool


class AgentUsage(BaseModel):
    """Honest measured latency and provider token usage (None when unavailable)."""

    model_config = ConfigDict(frozen=True)

    model: str
    llm_provider: str | None = None
    rounds: int = Field(ge=0)
    tool_calls: int = Field(ge=0)
    total_latency_ms: float = Field(ge=0.0)
    model_latency_ms: float = Field(ge=0.0)
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


class ChatResponse(BaseModel):
    """Response payload for POST /api/chat."""

    model_config = ConfigDict(frozen=True)

    conversation_id: uuid.UUID
    reply: str
    tool_trace: list[ToolTraceEntry] = Field(default_factory=list)
    pending_confirmation: PendingConfirmationSummary | None = None
    receipt: ConstraintReceipt | None = None
    usage: AgentUsage | None = None
    llm_provider: str | None = None
    prompt_version: str
