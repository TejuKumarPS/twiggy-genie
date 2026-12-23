"""Bounded Groq tool-calling loop, Constraint Receipt builder, and deterministic approval gate.

All commerce facts, policies, and mutations execute strictly through the
AgentToolClient protocol (MCPToolSession over /mcp in production). This module
never imports app.commerce directly.
"""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from groq import AsyncGroq, RateLimitError

from app.agent.client import AgentToolClient, MCPToolOutcome, MCPToolSpec
from app.agent.prompts import PROMPT_VERSION, build_system_prompt
from app.agent.schemas import (
    AgentUsage,
    ChatResponse,
    ConstraintReceipt,
    ConstraintReceiptItem,
    ToolTraceEntry,
)
from app.agent.state import ConversationState, ConversationStore, PendingConfirmationState
from app.auth.schemas import AuthenticatedUser
from app.config import Settings

ALLERGEN_DISCLAIMER = (
    "Evaluated against declared catalogue allergens only; "
    "cross-contamination and medical safety are not guaranteed."
)

CART_MUTATING_TOOLS: frozenset[str] = frozenset(
    {"add_to_cart", "update_cart_item", "remove_from_cart", "replace_cart_item"}
)

# Exact allowlist of short, pure affirmative responses (English + Hinglish/Hindi).
# Mixed-intent or injected text (e.g. "yes but change the paneer") never matches.
EXPLICIT_AFFIRMATIONS: frozenset[str] = frozenset(
    {
        "yes",
        "yep",
        "yeah",
        "yup",
        "sure",
        "ok",
        "okay",
        "confirm",
        "confirmed",
        "proceed",
        "approved",
        "yes please",
        "yes confirm",
        "yes proceed",
        "yes do it",
        "yes place it",
        "yes place the order",
        "yes go ahead",
        "ok confirm",
        "ok go ahead",
        "ok place it",
        "okay confirm",
        "okay go ahead",
        "confirm order",
        "confirm it",
        "go ahead",
        "do it",
        "place it",
        "place order",
        "place the order",
        "looks good",
        "looks good place it",
        "sounds good",
        "haan",
        "ha",
        "han",
        "ji",
        "haan ji",
        "han ji",
        "haan confirm",
        "haan kar do",
        "haan kardo",
        "haan order kar do",
        "haan place kar do",
        "kar do",
        "kardo",
        "order kar do",
        "place kar do",
        "ok kar do",
        "theek hai",
        "thik hai",
        "sahi hai",
        "theek hai kar do",
        "theek hai order kar do",
        "sahi hai order kar do",
        "हाँ",
        "हां",
        "जी",
        "जी हाँ",
        "ठीक है",
        "कर दो",
        "ऑर्डर कर दो",
    }
)

_TRAILING_PUNCT_RE = re.compile(r"[.!,।]+$")
_MULTI_SPACE_RE = re.compile(r"\s+")


class AgentProviderError(Exception):
    """Raised when the configured LLM provider fails (sanitized, no secret leakage)."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retry_after_seconds: int | None = None,
        is_rate_limit: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds
        self.is_rate_limit = is_rate_limit


def _parse_retry_after_seconds(exc: BaseException) -> int | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    raw = headers.get("retry-after")
    if raw is None:
        return None
    try:
        value = float(str(raw).strip())
        if math.isfinite(value) and value >= 0:
            return math.ceil(value)
    except ValueError:
        return None
    return None


@dataclass(frozen=True)
class LLMToolCall:
    """Normalized tool call emitted by an LLM response."""

    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class LLMResponse:
    """Normalized chat-completion response returned by any LLMClient adapter."""

    content: str | None
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    latency_ms: float = 0.0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


class LLMClient(Protocol):
    """Protocol implemented by GroqLLMClient and scripted unit-test fakes."""

    model: str

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse: ...


class GroqLLMClient:
    """Async adapter around the official Groq SDK."""

    def __init__(self, *, api_key: str, model: str, timeout_seconds: float = 30.0) -> None:
        self._api_key = api_key
        self.model = model
        self._timeout_seconds = timeout_seconds

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        client = AsyncGroq(api_key=self._api_key, timeout=self._timeout_seconds)
        started = time.perf_counter()
        try:
            kwargs: dict[str, Any] = {
                "model": self.model,
                "messages": messages,
                "temperature": 0.1,
            }
            if tools:
                kwargs["tools"] = tools
                kwargs["tool_choice"] = "auto"
            raw = await client.chat.completions.create(**kwargs)
        except Exception as exc:
            status_code = getattr(exc, "status_code", None)
            numeric_status = status_code if isinstance(status_code, int) else None
            if isinstance(exc, RateLimitError) or numeric_status == 429:
                retry_after = _parse_retry_after_seconds(exc)
                raise AgentProviderError(
                    "LLM provider rate limit reached. Please retry shortly.",
                    status_code=429,
                    retry_after_seconds=retry_after,
                    is_rate_limit=True,
                ) from None
            raise AgentProviderError(
                f"LLM provider request failed ({type(exc).__name__}).",
                status_code=numeric_status,
                is_rate_limit=False,
            ) from None
        finally:
            await client.close()

        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        choice = raw.choices[0].message if raw.choices else None
        content = choice.content if choice is not None else None
        parsed_calls: list[LLMToolCall] = []
        if choice is not None and choice.tool_calls:
            for tc in choice.tool_calls:
                parsed_calls.append(
                    LLMToolCall(
                        id=str(tc.id),
                        name=str(tc.function.name),
                        arguments=str(tc.function.arguments or "{}"),
                    )
                )

        usage = getattr(raw, "usage", None)
        prompt_tokens = getattr(usage, "prompt_tokens", None) if usage is not None else None
        completion_tokens = getattr(usage, "completion_tokens", None) if usage is not None else None
        total_tokens = getattr(usage, "total_tokens", None) if usage is not None else None
        return LLMResponse(
            content=content,
            tool_calls=parsed_calls,
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
        )


def is_explicit_affirmation(message: str) -> bool:
    """Return True only for short, pure, unambiguous affirmative confirmations."""
    if not isinstance(message, str):
        return False
    cleaned = message.strip()
    if not cleaned or len(cleaned) > 40 or "?" in cleaned:
        return False
    normalized = _MULTI_SPACE_RE.sub(" ", _TRAILING_PUNCT_RE.sub("", cleaned).strip().casefold())
    return normalized in EXPLICIT_AFFIRMATIONS


def mcp_tools_to_groq_tools(tools: list[MCPToolSpec]) -> list[dict[str, Any]]:
    """Convert MCP tools/list schemas into Groq OpenAI-compatible tool definitions."""
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.input_schema,
            },
        }
        for tool in tools
    ]


def _extract_error_code(text: str) -> str:
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return "TOOL_ERROR"
    if isinstance(parsed, dict) and isinstance(parsed.get("code"), str):
        return parsed["code"]
    return "TOOL_ERROR"


def _blocked_tool_json(code: str, message: str, **extra: Any) -> str:
    payload: dict[str, Any] = {
        "code": code,
        "message": message,
        "reason_codes": [code],
        **extra,
    }
    return json.dumps(payload)


def _parse_iso_datetime(value: Any, fallback: datetime) -> datetime:
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value)
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
        except ValueError:
            return fallback
    return fallback


def build_constraint_receipt(
    preview_data: dict[str, Any],
    user: AuthenticatedUser,
    *,
    fallback_now: datetime,
) -> ConstraintReceipt:
    """Build a deterministic Constraint Receipt from preview_order MCP structured content."""
    restaurant = preview_data.get("restaurant") or {}
    raw_items = preview_data.get("items") or []
    items = [
        ConstraintReceiptItem(
            dish_id=str(item["dish_id"]),
            name=str(item["name"]),
            quantity=int(item["quantity"]),
            unit_price=item["unit_price"],
            line_total=item["line_total"],
        )
        for item in raw_items
    ]
    return ConstraintReceipt(
        confirmation_id=str(preview_data["confirmation_id"]),
        restaurant_id=str(restaurant.get("id", "")),
        restaurant_name=str(restaurant.get("name", "")),
        city=str(restaurant.get("city", user.city)),
        items=items,
        subtotal=preview_data["subtotal"],
        eta_minutes=int(preview_data["eta_minutes"]),
        diet_policy=user.diet,
        declared_allergens=list(user.allergens),
        allergen_disclaimer=ALLERGEN_DISCLAIMER,
        required_acknowledgements=list(preview_data.get("required_acknowledgements") or []),
        missing_acknowledgements=list(preview_data.get("missing_acknowledgements") or []),
        expires_at=_parse_iso_datetime(preview_data.get("expires_at"), fallback_now),
        orderable=bool(preview_data.get("orderable", False)),
    )


def summarize_tool_outcome(
    tool_name: str,
    arguments: dict[str, Any],
    data: dict[str, Any] | None,
    outcome: str,
    error_code: str | None,
) -> str:
    """Produce a concise one-line operational summary without CoT or sensitive data."""
    if outcome == "blocked":
        return f"Blocked {tool_name}: {error_code or 'POLICY_BLOCKED'}."
    if outcome == "error":
        return f"{tool_name} failed: {error_code or 'TOOL_ERROR'}."
    if data is None:
        return f"Executed {tool_name}."

    if tool_name == "search_restaurants":
        return f"Found {data.get('total', 0)} restaurants in {data.get('city', 'requested city')}."
    if tool_name == "get_menu":
        rest = data.get("restaurant") or {}
        return f"Loaded {data.get('total_dishes', 0)} dishes for {rest.get('id', 'restaurant')}."
    if tool_name in CART_MUTATING_TOOLS or tool_name == "view_cart":
        return (
            f"Cart now has {data.get('item_count', 0)} item(s), "
            f"subtotal INR {data.get('subtotal', 0)}."
        )
    if tool_name == "preview_order":
        acks = data.get("missing_acknowledgements") or []
        ack_note = f" (needs ack: {', '.join(acks)})" if acks else ""
        return (
            f"Preview ready: INR {data.get('subtotal', 0)}, "
            f"ETA {data.get('eta_minutes', '?')}m{ack_note}."
        )
    if tool_name == "place_order":
        return f"Order {data.get('id', '')} placed (INR {data.get('total', 0)})."
    if tool_name in ("track_order", "cancel_order"):
        return f"Order {data.get('id', '')} status is {data.get('status', 'unknown')}."
    return f"Executed {tool_name} with {len(arguments)} argument(s)."


def _check_place_order_gate(
    state: ConversationState,
    user_message: str,
    args: dict[str, Any],
    *,
    now: datetime,
    previewed_this_turn: bool,
) -> tuple[str, str] | None:
    """Return (error_code, error_json) if place_order must be blocked, else None."""
    state.prune_expired_confirmation(now)
    pending = state.pending_confirmation
    if pending is None:
        return (
            "CONFIRMATION_REQUIRED",
            _blocked_tool_json(
                "CONFIRMATION_REQUIRED",
                "Call preview_order first and present the summary before placing an order.",
            ),
        )
    if previewed_this_turn:
        return (
            "USER_AFFIRMATION_REQUIRED",
            _blocked_tool_json(
                "USER_AFFIRMATION_REQUIRED",
                "Present the new preview summary and wait for the user's explicit confirmation.",
            ),
        )
    if not pending.orderable or pending.missing_acknowledgements:
        return (
            "APPROVAL_REQUIRED",
            _blocked_tool_json(
                "APPROVAL_REQUIRED",
                "Explicit user acknowledgement is required for budget or high-value rules.",
                missing_acknowledgements=list(pending.missing_acknowledgements),
            ),
        )
    if not is_explicit_affirmation(user_message):
        return (
            "USER_AFFIRMATION_REQUIRED",
            _blocked_tool_json(
                "USER_AFFIRMATION_REQUIRED",
                "User has not explicitly affirmed placing the order. Ask for a clear yes.",
            ),
        )
    requested_id = str(args.get("confirmation_id") or "").strip()
    if requested_id and requested_id != pending.confirmation_id:
        return (
            "CONFIRMATION_MISMATCH",
            _blocked_tool_json(
                "CONFIRMATION_MISMATCH",
                "Requested confirmation_id does not match the active pending preview.",
            ),
        )
    return None


def _pending_prompt_text(state: ConversationState) -> str | None:
    pending = state.pending_confirmation
    if pending is None:
        return None
    missing = (
        f", missing_ack={','.join(pending.missing_acknowledgements)}"
        if pending.missing_acknowledgements
        else ""
    )
    return (
        f"id={pending.confirmation_id}, expires_at={pending.expires_at.isoformat()}, "
        f"orderable={pending.orderable}{missing}"
    )


def _apply_successful_tool_state(
    state: ConversationState,
    tool_name: str,
    data: dict[str, Any] | None,
    user: AuthenticatedUser,
    *,
    now: datetime,
) -> ConstraintReceipt | None:
    if data is None:
        return None

    if tool_name in CART_MUTATING_TOOLS:
        # Any cart edit invalidates prior confirmation previews.
        state.pending_confirmation = None
        restaurant = data.get("restaurant")
        if isinstance(restaurant, dict) and restaurant.get("id"):
            state.active_restaurant_id = str(restaurant["id"])
            state.active_restaurant_name = str(restaurant.get("name") or restaurant["id"])
            state.stage = "cart_active"
        else:
            state.active_restaurant_id = None
            state.active_restaurant_name = None
            state.stage = "browsing"
        return None

    if tool_name == "view_cart":
        restaurant = data.get("restaurant")
        if isinstance(restaurant, dict) and restaurant.get("id"):
            state.active_restaurant_id = str(restaurant["id"])
            state.active_restaurant_name = str(restaurant.get("name") or restaurant["id"])
        return None

    if tool_name == "preview_order":
        receipt = build_constraint_receipt(data, user, fallback_now=now)
        state.active_restaurant_id = receipt.restaurant_id
        state.active_restaurant_name = receipt.restaurant_name
        state.pending_confirmation = PendingConfirmationState(
            confirmation_id=receipt.confirmation_id,
            expires_at=receipt.expires_at,
            required_acknowledgements=list(receipt.required_acknowledgements),
            missing_acknowledgements=list(receipt.missing_acknowledgements),
            orderable=receipt.orderable,
            receipt=receipt,
        )
        state.stage = "awaiting_confirmation"
        return receipt

    if tool_name == "place_order":
        state.pending_confirmation = None
        state.active_restaurant_id = None
        state.active_restaurant_name = None
        state.stage = "ordered"
        return None

    return None


def _accumulate_usage(
    totals: dict[str, int | None],
    resp: LLMResponse,
) -> None:
    for field_name in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = getattr(resp, field_name)
        if value is None:
            continue
        current = totals[field_name]
        totals[field_name] = value if current is None else current + value


async def run_agent_turn(
    *,
    user: AuthenticatedUser,
    user_message: str,
    conversation_id: Any,
    settings: Settings,
    store: ConversationStore,
    llm_client: LLMClient,
    mcp_client: AgentToolClient,
    now: datetime | None = None,
) -> ChatResponse:
    """Execute one bounded tool-calling turn strictly over MCP tools."""
    turn_started = time.perf_counter()
    current_time = now if now is not None else datetime.now(UTC)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=UTC)

    state = store.get_or_create(
        user_id=user.user_id,
        conversation_id=conversation_id,
        now=current_time,
    )
    tool_specs = await mcp_client.list_tools()
    groq_tools = mcp_tools_to_groq_tools(tool_specs)

    system_prompt = build_system_prompt(
        user,
        active_restaurant_id=state.active_restaurant_id,
        active_restaurant_name=state.active_restaurant_name,
        pending_confirmation_summary=_pending_prompt_text(state),
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        *state.messages,
        {"role": "user", "content": user_message},
    ]

    tool_trace: list[ToolTraceEntry] = []
    turn_receipt: ConstraintReceipt | None = None
    previewed_this_turn = False
    rounds = 0
    total_tool_calls = 0
    model_latency_ms = 0.0
    token_totals: dict[str, int | None] = {
        "prompt_tokens": None,
        "completion_tokens": None,
        "total_tokens": None,
    }
    reply = ""
    hit_cap = False

    max_rounds = settings.agent_max_model_rounds
    max_tools = settings.agent_max_tool_calls_per_turn

    for _ in range(max_rounds):
        rounds += 1
        llm_resp = await llm_client.complete(messages, groq_tools)
        model_latency_ms += llm_resp.latency_ms
        _accumulate_usage(token_totals, llm_resp)

        if not llm_resp.tool_calls:
            reply = (llm_resp.content or "").strip()
            break

        messages.append(
            {
                "role": "assistant",
                "content": llm_resp.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.name, "arguments": tc.arguments},
                    }
                    for tc in llm_resp.tool_calls
                ],
            }
        )

        for tc in llm_resp.tool_calls:
            if total_tool_calls >= max_tools:
                hit_cap = True
                tool_trace.append(
                    ToolTraceEntry(
                        tool_name=tc.name,
                        arguments={},
                        summary=f"Stopped at tool-call limit ({max_tools}).",
                        outcome="blocked",
                        error_code="TOOL_CALL_LIMIT_REACHED",
                        duration_ms=0.0,
                    )
                )
                break

            total_tool_calls += 1
            call_started = time.perf_counter()

            try:
                parsed_args = json.loads(tc.arguments) if tc.arguments.strip() else {}
                if not isinstance(parsed_args, dict):
                    raise ValueError("Arguments must be a JSON object.")
            except (json.JSONDecodeError, ValueError):
                duration_ms = round((time.perf_counter() - call_started) * 1000.0, 2)
                err_text = _blocked_tool_json(
                    "INVALID_TOOL_ARGUMENTS",
                    "Tool arguments must be a valid JSON object.",
                )
                tool_trace.append(
                    ToolTraceEntry(
                        tool_name=tc.name,
                        arguments={},
                        summary=f"{tc.name} failed: INVALID_TOOL_ARGUMENTS.",
                        outcome="error",
                        error_code="INVALID_TOOL_ARGUMENTS",
                        duration_ms=duration_ms,
                    )
                )
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": err_text})
                continue

            if tc.name == "place_order":
                gate_block = _check_place_order_gate(
                    state,
                    user_message,
                    parsed_args,
                    now=current_time,
                    previewed_this_turn=previewed_this_turn,
                )
                if gate_block is not None:
                    error_code, err_text = gate_block
                    duration_ms = round((time.perf_counter() - call_started) * 1000.0, 2)
                    tool_trace.append(
                        ToolTraceEntry(
                            tool_name=tc.name,
                            arguments=parsed_args,
                            summary=summarize_tool_outcome(
                                tc.name, parsed_args, None, "blocked", error_code
                            ),
                            outcome="blocked",
                            error_code=error_code,
                            duration_ms=duration_ms,
                        )
                    )
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": err_text})
                    continue

            try:
                mcp_outcome: MCPToolOutcome = await mcp_client.call_tool(tc.name, parsed_args)
            except Exception as exc:
                duration_ms = round((time.perf_counter() - call_started) * 1000.0, 2)
                err_code = "MCP_TOOL_ERROR"
                err_text = _blocked_tool_json(
                    err_code,
                    f"Tool call failed unexpectedly ({type(exc).__name__}).",
                )
                tool_trace.append(
                    ToolTraceEntry(
                        tool_name=tc.name,
                        arguments=parsed_args,
                        summary=summarize_tool_outcome(
                            tc.name, parsed_args, None, "error", err_code
                        ),
                        outcome="error",
                        error_code=err_code,
                        duration_ms=duration_ms,
                    )
                )
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": err_text})
                continue

            duration_ms = round((time.perf_counter() - call_started) * 1000.0, 2)
            if mcp_outcome.is_error:
                error_code = _extract_error_code(mcp_outcome.text)
                tool_trace.append(
                    ToolTraceEntry(
                        tool_name=tc.name,
                        arguments=parsed_args,
                        summary=summarize_tool_outcome(
                            tc.name, parsed_args, None, "error", error_code
                        ),
                        outcome="error",
                        error_code=error_code,
                        duration_ms=duration_ms,
                    )
                )
                messages.append(
                    {"role": "tool", "tool_call_id": tc.id, "content": mcp_outcome.text}
                )
                continue

            data = mcp_outcome.structured_content
            if data is None and mcp_outcome.text:
                try:
                    decoded = json.loads(mcp_outcome.text)
                    data = decoded if isinstance(decoded, dict) else None
                except json.JSONDecodeError:
                    data = None

            new_receipt = _apply_successful_tool_state(
                state,
                tc.name,
                data,
                user,
                now=current_time,
            )
            if tc.name == "preview_order" and new_receipt is not None:
                previewed_this_turn = True
                turn_receipt = new_receipt
            elif tc.name in CART_MUTATING_TOOLS or tc.name == "place_order":
                # Keep returned receipt strictly consistent with invalidated/consumed state.
                turn_receipt = None

            tool_trace.append(
                ToolTraceEntry(
                    tool_name=tc.name,
                    arguments=parsed_args,
                    summary=summarize_tool_outcome(tc.name, parsed_args, data, "ok", None),
                    outcome="ok",
                    duration_ms=duration_ms,
                )
            )
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": mcp_outcome.text})

        if hit_cap:
            reply = (llm_resp.content or "").strip()
            break

    if not reply:
        if hit_cap:
            summaries = "; ".join(entry.summary for entry in tool_trace if entry.outcome == "ok")
            reply = (
                "I reached the tool-call limit for this turn. "
                + (f"What I completed so far: {summaries}." if summaries else "")
                + " Please tell me how you'd like to continue."
            ).strip()
        else:
            summaries = "; ".join(entry.summary for entry in tool_trace if entry.outcome == "ok")
            reply = (
                "I stopped after reaching the maximum reasoning steps for this turn. "
                + (f"Completed so far: {summaries}." if summaries else "")
                + " Please refine your request or confirm the next step."
            ).strip()

    state.prune_expired_confirmation(current_time)
    state.append_turn(user_message, reply, limit=store.history_limit)
    store.save(state, now=current_time)

    total_latency_ms = round((time.perf_counter() - turn_started) * 1000.0, 2)
    usage = AgentUsage(
        model=llm_client.model,
        rounds=rounds,
        tool_calls=total_tool_calls,
        total_latency_ms=total_latency_ms,
        model_latency_ms=round(model_latency_ms, 2),
        prompt_tokens=token_totals["prompt_tokens"],
        completion_tokens=token_totals["completion_tokens"],
        total_tokens=token_totals["total_tokens"],
    )
    return ChatResponse(
        conversation_id=state.conversation_id,
        reply=reply,
        tool_trace=tool_trace,
        pending_confirmation=(
            state.pending_confirmation.to_summary()
            if state.pending_confirmation is not None
            else None
        ),
        receipt=turn_receipt,
        usage=usage,
        prompt_version=PROMPT_VERSION,
    )
