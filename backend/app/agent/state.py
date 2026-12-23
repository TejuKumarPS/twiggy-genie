"""In-process, single-process conversation state store for the bounded Genie agent.

LIMITATION: State is stored purely in memory inside one Python process and is
non-durable across restarts or multiple workers. Durable database-backed
conversation persistence is deferred to a later task.
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from app.agent.schemas import ConstraintReceipt, PendingConfirmationSummary

ConversationStage = Literal["browsing", "cart_active", "awaiting_confirmation", "ordered"]


class ConversationNotFoundError(Exception):
    """Raised when a conversation ID does not exist or belongs to a different user."""


def _ensure_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


@dataclass
class PendingConfirmationState:
    """Pending preview_order confirmation tracked in conversation state."""

    confirmation_id: str
    expires_at: datetime
    required_acknowledgements: list[str]
    missing_acknowledgements: list[str]
    orderable: bool
    receipt: ConstraintReceipt | None = None

    def is_expired(self, now: datetime) -> bool:
        return _ensure_utc(self.expires_at) <= _ensure_utc(now)

    def to_summary(self) -> PendingConfirmationSummary:
        return PendingConfirmationSummary(
            confirmation_id=self.confirmation_id,
            expires_at=self.expires_at,
            required_acknowledgements=list(self.required_acknowledgements),
            missing_acknowledgements=list(self.missing_acknowledgements),
            orderable=self.orderable,
        )


@dataclass
class ConversationState:
    """Structured per-conversation state owned by exactly one authenticated user."""

    conversation_id: uuid.UUID
    user_id: uuid.UUID
    messages: list[dict[str, Any]] = field(default_factory=list)
    active_restaurant_id: str | None = None
    active_restaurant_name: str | None = None
    pending_confirmation: PendingConfirmationState | None = None
    stage: ConversationStage = "browsing"
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def prune_expired_confirmation(self, now: datetime) -> None:
        if self.pending_confirmation is not None and self.pending_confirmation.is_expired(now):
            self.pending_confirmation = None
            if self.stage == "awaiting_confirmation":
                self.stage = "cart_active" if self.active_restaurant_id else "browsing"

    def append_turn(self, user_message: str, assistant_reply: str, *, limit: int) -> None:
        self.messages.append({"role": "user", "content": user_message})
        self.messages.append({"role": "assistant", "content": assistant_reply})
        if len(self.messages) > limit:
            self.messages = self.messages[-limit:]


class ConversationStore:
    """Thread-safe in-memory conversation store with TTL cleanup and owner isolation."""

    def __init__(self, *, ttl_seconds: int = 3600, history_limit: int = 12) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive.")
        if history_limit < 2:
            raise ValueError("history_limit must be at least 2.")
        self._ttl_seconds = ttl_seconds
        self._history_limit = history_limit
        self._lock = threading.Lock()
        self._conversations: dict[uuid.UUID, ConversationState] = {}

    @property
    def history_limit(self) -> int:
        return self._history_limit

    def _cleanup_expired_locked(self, now: datetime) -> None:
        cutoff = now - timedelta(seconds=self._ttl_seconds)
        expired_ids = [
            cid for cid, state in self._conversations.items() if state.updated_at <= cutoff
        ]
        for cid in expired_ids:
            self._conversations.pop(cid, None)

    def get_or_create(
        self,
        *,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID | None = None,
        now: datetime | None = None,
    ) -> ConversationState:
        """Fetch an owned conversation or create a new one after pruning expired entries."""
        current = _ensure_utc(now if now is not None else datetime.now(UTC))
        with self._lock:
            self._cleanup_expired_locked(current)
            if conversation_id is None:
                new_id = uuid.uuid4()
                state = ConversationState(
                    conversation_id=new_id,
                    user_id=user_id,
                    updated_at=current,
                )
                self._conversations[new_id] = state
                return state

            existing = self._conversations.get(conversation_id)
            if existing is None or existing.user_id != user_id:
                raise ConversationNotFoundError(f"Conversation '{conversation_id}' not found.")
            existing.prune_expired_confirmation(current)
            existing.updated_at = current
            return existing

    def save(self, state: ConversationState, *, now: datetime | None = None) -> None:
        """Update timestamp and retain conversation state."""
        current = _ensure_utc(now if now is not None else datetime.now(UTC))
        with self._lock:
            state.updated_at = current
            self._conversations[state.conversation_id] = state

    def count(self) -> int:
        """Return number of currently retained conversations."""
        with self._lock:
            return len(self._conversations)
