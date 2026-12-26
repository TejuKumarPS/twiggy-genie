"""Unit tests for OpenAICompatLLMClient, provider factory, and fallback behavior."""

from __future__ import annotations

import json
import uuid
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agent.client import MCPToolOutcome, MCPToolSpec
from app.agent.service import (
    AgentProviderError,
    FallbackLLMClient,
    GroqLLMClient,
    LLMResponse,
    OpenAICompatLLMClient,
    build_llm_client,
)
from app.auth.dependencies import get_current_user
from app.auth.schemas import AuthenticatedUser
from app.config import Settings
from app.main import create_app


def _make_user() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        is_eval=True,
        diet="veg",
        allergens=[],
        city="Bengaluru",
        address="Simulated test address, Bengaluru",
        lat=12.9716,
        lng=77.5946,
        budget_paise=50000,
        profile_version=1,
    )


class _FakeMCP:
    async def __aenter__(self) -> _FakeMCP:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def list_tools(self) -> list[MCPToolSpec]:
        return [
            MCPToolSpec(
                name="view_cart",
                description="View cart",
                input_schema={"type": "object", "properties": {}},
            )
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> MCPToolOutcome:
        return MCPToolOutcome(is_error=False, text="{}", structured_content={})


class _StubLLM:
    def __init__(
        self,
        provider: str,
        model: str,
        *,
        reply: str = "ok",
        error: AgentProviderError | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self._reply = reply
        self._error = error
        self.calls = 0

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        self.calls += 1
        if self._error is not None:
            raise self._error
        return LLMResponse(
            content=self._reply,
            tool_calls=[],
            latency_ms=12.5,
            prompt_tokens=10,
            completion_tokens=5,
            total_tokens=15,
        )


def _mock_settings(**overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "llm_provider": "groq",
        "llm_provider_fallback": None,
        "groq_api_key": None,
        "groq_model": None,
        "gemini_api_key": None,
        "gemini_model": None,
        "openrouter_api_key": None,
        "openrouter_model": None,
        "app_url": None,
        "app_title": None,
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)


async def test_openai_compat_success_with_tool_calls_and_headers() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["referer"] = request.headers.get("http-referer")
        captured["title"] = request.headers.get("x-title")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "function": {
                                        "name": "search_restaurants",
                                        "arguments": '{"city": "Bengaluru"}',
                                    },
                                }
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 25, "total_tokens": 145},
            },
        )

    client = OpenAICompatLLMClient(
        provider="openrouter",
        api_key="or-test-key",
        model="google/gemini-2.5-flash",
        base_url="https://openrouter.ai/api/v1",
        extra_headers={"HTTP-Referer": "https://twiggy.example", "X-Title": "Twiggy Genie"},
        transport=httpx.MockTransport(handler),
    )
    resp = await client.complete(
        messages=[{"role": "user", "content": "hi"}],
        tools=[{"type": "function", "function": {"name": "search_restaurants"}}],
    )

    assert captured["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert captured["auth"] == "Bearer or-test-key"
    assert captured["referer"] == "https://twiggy.example"
    assert captured["title"] == "Twiggy Genie"
    assert captured["body"]["tool_choice"] == "auto"
    assert resp.content is None
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].id == "call_1"
    assert resp.tool_calls[0].name == "search_restaurants"
    assert json.loads(resp.tool_calls[0].arguments) == {"city": "Bengaluru"}
    assert resp.prompt_tokens == 120
    assert resp.completion_tokens == 25
    assert resp.total_tokens == 145
    assert resp.latency_ms >= 0.0


async def test_openai_compat_text_only_and_missing_usage_defaults_to_zero() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Hello from Gemini!"}}]},
        )

    client = OpenAICompatLLMClient(
        provider="gemini",
        api_key="gem-test-key",
        model="gemini-2.5-flash",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        transport=httpx.MockTransport(handler),
    )
    resp = await client.complete(messages=[{"role": "user", "content": "hi"}], tools=[])

    assert resp.content == "Hello from Gemini!"
    assert resp.tool_calls == []
    assert resp.prompt_tokens == 0
    assert resp.completion_tokens == 0
    assert resp.total_tokens == 0


async def test_openai_compat_429_parses_retry_after_and_sanitizes_body() -> None:
    secret_body = "secret-provider-internal-token-xyz"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "12"}, text=secret_body)

    client = OpenAICompatLLMClient(
        provider="gemini",
        api_key="gem-test-key",
        model="gemini-2.5-flash",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(AgentProviderError) as exc_info:
        await client.complete(messages=[{"role": "user", "content": "hi"}], tools=[])

    err = exc_info.value
    assert err.is_rate_limit is True
    assert err.status_code == 429
    assert err.retry_after_seconds == 12
    assert secret_body not in str(err)


async def test_openai_compat_5xx_and_malformed_body_raise_sanitized_errors() -> None:
    def handler_503(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="internal-stack-trace")

    client_503 = OpenAICompatLLMClient(
        provider="openrouter",
        api_key="or-key",
        model="test/model",
        base_url="https://openrouter.ai/api/v1",
        transport=httpx.MockTransport(handler_503),
    )
    with pytest.raises(AgentProviderError) as exc_503:
        await client_503.complete(messages=[], tools=[])
    assert exc_503.value.status_code == 503
    assert exc_503.value.is_rate_limit is False
    assert "internal-stack-trace" not in str(exc_503.value)

    def handler_bad_json(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not-json{{{")

    client_bad = OpenAICompatLLMClient(
        provider="gemini",
        api_key="g-key",
        model="gemini-2.5-flash",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        transport=httpx.MockTransport(handler_bad_json),
    )
    with pytest.raises(AgentProviderError) as exc_bad:
        await client_bad.complete(messages=[], tools=[])
    assert exc_bad.value.status_code == 502

    def handler_no_choices(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": []})

    client_empty = OpenAICompatLLMClient(
        provider="gemini",
        api_key="g-key",
        model="gemini-2.5-flash",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        transport=httpx.MockTransport(handler_no_choices),
    )
    with pytest.raises(AgentProviderError) as exc_empty:
        await client_empty.complete(messages=[], tools=[])
    assert exc_empty.value.status_code == 502


def test_factory_selects_groq_gemini_openrouter_and_missing_returns_503() -> None:
    groq_s = _mock_settings(groq_api_key="gsk-test", groq_model="openai/gpt-oss-20b")
    groq_c = build_llm_client(groq_s)
    assert isinstance(groq_c, GroqLLMClient)
    assert groq_c.provider == "groq"

    gem_s = _mock_settings(
        llm_provider="gemini",
        gemini_api_key="AIza-test",
        gemini_model="gemini-2.5-flash",
    )
    gem_c = build_llm_client(gem_s)
    assert isinstance(gem_c, OpenAICompatLLMClient)
    assert gem_c.provider == "gemini"

    or_s = _mock_settings(
        llm_provider="openrouter",
        openrouter_api_key="sk-or-test",
        openrouter_model="google/gemini-2.5-flash",
        app_url="https://twiggy.example",
        app_title="Twiggy Genie",
    )
    or_c = build_llm_client(or_s)
    assert isinstance(or_c, OpenAICompatLLMClient)
    assert or_c.provider == "openrouter"

    missing_s = _mock_settings(llm_provider="gemini")
    assert build_llm_client(missing_s) is None

    app = create_app(missing_s)
    user = _make_user()
    app.dependency_overrides[get_current_user] = lambda: user
    with TestClient(app) as http:
        resp = http.post(
            "/api/chat",
            headers={"Authorization": "Bearer test-token-value"},
            json={"message": "hello"},
        )
    assert resp.status_code == 503
    assert resp.json()["detail"]["code"] == "LLM_NOT_CONFIGURED"


def test_fallback_on_429_reports_fallback_provider_and_no_fallback_returns_429() -> None:
    primary_err = AgentProviderError(
        "groq rate limit reached.",
        status_code=429,
        retry_after_seconds=30,
        is_rate_limit=True,
    )
    primary = _StubLLM("groq", "openai/gpt-oss-20b", error=primary_err)
    fallback = _StubLLM("gemini", "gemini-2.5-flash", reply="Served by Gemini fallback")
    wrapped = FallbackLLMClient(primary, fallback)

    app = create_app(_mock_settings(llm_provider="groq", llm_provider_fallback="gemini"))
    user = _make_user()
    app.dependency_overrides[get_current_user] = lambda: user
    app.state.agent_llm_client = wrapped

    with (
        patch("app.agent.routes.open_mcp_tool_session", return_value=_FakeMCP()),
        TestClient(app) as http,
    ):
        resp = http.post(
            "/api/chat",
            headers={"Authorization": "Bearer test-token-value"},
            json={"message": "hello"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert primary.calls == 1
    assert fallback.calls == 1
    assert body["reply"] == "Served by Gemini fallback"
    assert body["llm_provider"] == "gemini"
    assert body["usage"]["llm_provider"] == "gemini"
    assert body["usage"]["model"] == "gemini-2.5-flash"

    # Without fallback configured, primary 429 propagates cleanly.
    primary_only = _StubLLM("groq", "openai/gpt-oss-20b", error=primary_err)
    app_no_fb = create_app(_mock_settings(llm_provider="groq"))
    app_no_fb.dependency_overrides[get_current_user] = lambda: user
    app_no_fb.state.agent_llm_client = primary_only
    with (
        patch("app.agent.routes.open_mcp_tool_session", return_value=_FakeMCP()),
        TestClient(app_no_fb) as http,
    ):
        r429 = http.post(
            "/api/chat",
            headers={"Authorization": "Bearer test-token-value"},
            json={"message": "hello"},
        )
    assert r429.status_code == 429
    assert r429.headers["Retry-After"] == "30"
    assert r429.json()["detail"]["code"] == "LLM_RATE_LIMITED"


async def test_openai_compat_preserves_extra_content_for_thought_signature() -> None:
    sig = {"google": {"thought_signature": "sig-abc-123"}}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "id": "call_sig",
                                    "type": "function",
                                    "function": {
                                        "name": "search_restaurants",
                                        "arguments": '{"city": "Pune"}',
                                    },
                                    "extra_content": sig,
                                }
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10},
            },
        )

    client = OpenAICompatLLMClient(
        provider="gemini",
        api_key="gem-key",
        model="gemini-3.5-flash-lite",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        transport=httpx.MockTransport(handler),
    )
    resp = await client.complete(messages=[{"role": "user", "content": "hi"}], tools=[])
    assert resp.tool_calls[0].extra_content == sig
