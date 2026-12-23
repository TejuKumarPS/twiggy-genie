"""Authenticated POST /api/chat route driving the bounded Groq agent over /mcp."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.agent.client import open_mcp_tool_session
from app.agent.schemas import ChatRequest, ChatResponse
from app.agent.service import AgentProviderError, GroqLLMClient, LLMClient, run_agent_turn
from app.agent.state import ConversationNotFoundError, ConversationStore
from app.auth.dependencies import get_current_user
from app.auth.schemas import AuthenticatedUser
from app.auth.service import AUTH_ERROR_MESSAGE, AuthenticationError, parse_bearer_token
from app.config import Settings

router = APIRouter(prefix="/api", tags=["chat"])


def unwrap_agent_error(
    exc: BaseException,
) -> ConversationNotFoundError | AgentProviderError | None:
    """Recursively unwrap BaseExceptionGroup raised by AnyIO task groups inside MCP."""
    if isinstance(exc, (ConversationNotFoundError, AgentProviderError)):
        return exc
    if isinstance(exc, BaseExceptionGroup):
        for sub in exc.exceptions:
            found = unwrap_agent_error(sub)
            if found is not None:
                return found
    return None


@router.post("/chat", response_model=ChatResponse)
async def chat_with_genie(
    payload: ChatRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> ChatResponse:
    """Run one bounded Genie agent turn using only the app's authenticated /mcp endpoint."""
    settings: Settings = request.app.state.settings
    injected_client: LLMClient | None = getattr(request.app.state, "agent_llm_client", None)

    if injected_client is not None:
        llm_client = injected_client
    elif settings.has_groq_config:
        assert settings.groq_api_key is not None and settings.groq_model is not None
        llm_client = GroqLLMClient(
            api_key=settings.groq_api_key.get_secret_value(),
            model=settings.groq_model,
        )
    else:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "LLM_NOT_CONFIGURED",
                "message": "Groq provider is not configured (set GROQ_API_KEY and GROQ_MODEL).",
            },
        )

    try:
        bearer_token = parse_bearer_token(request.headers.get("authorization"))
    except AuthenticationError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=AUTH_ERROR_MESSAGE,
            headers={"WWW-Authenticate": "Bearer"},
        ) from None

    store: ConversationStore = request.app.state.conversation_store
    try:
        async with open_mcp_tool_session(
            request.app,
            bearer_token,
            mcp_path=settings.mcp_path,
        ) as mcp_client:
            return await run_agent_turn(
                user=user,
                user_message=payload.message,
                conversation_id=payload.conversation_id,
                settings=settings,
                store=store,
                llm_client=llm_client,
                mcp_client=mcp_client,
            )
    except BaseException as exc:
        if isinstance(exc, (KeyboardInterrupt, SystemExit, asyncio.CancelledError)):
            raise
        unwrapped = unwrap_agent_error(exc)
        if isinstance(unwrapped, ConversationNotFoundError):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "code": "CONVERSATION_NOT_FOUND",
                    "message": "Conversation was not found for this user.",
                },
            ) from None
        if isinstance(unwrapped, AgentProviderError):
            if unwrapped.is_rate_limit or unwrapped.status_code == 429:
                detail: dict[str, Any] = {
                    "code": "LLM_RATE_LIMITED",
                    "message": "LLM provider rate limit reached. Please retry shortly.",
                }
                headers: dict[str, str] = {}
                if unwrapped.retry_after_seconds is not None:
                    detail["retry_after"] = unwrapped.retry_after_seconds
                    headers["Retry-After"] = str(unwrapped.retry_after_seconds)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=detail,
                    headers=headers,
                ) from None
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail={
                    "code": "LLM_PROVIDER_ERROR",
                    "message": str(unwrapped),
                },
            ) from None
        raise
