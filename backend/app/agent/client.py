"""Per-request real MCP client session connecting in-process to /mcp via ASGITransport."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

if TYPE_CHECKING:
    from fastapi import FastAPI

INTERNAL_MCP_BASE_URL = "http://127.0.0.1:8000"


@dataclass(frozen=True)
class MCPToolSpec:
    """Minimal MCP tool definition forwarded to the LLM tool schema converter."""

    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class MCPToolOutcome:
    """Normalized MCP tool invocation outcome."""

    is_error: bool
    text: str
    structured_content: dict[str, Any] | None = None


class AgentToolClient(Protocol):
    """Protocol implemented by both MCPToolSession and scripted unit-test fakes."""

    async def list_tools(self) -> list[MCPToolSpec]: ...

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> MCPToolOutcome: ...


class MCPToolSession:
    """Thin adapter around an active official MCP ClientSession."""

    def __init__(self, session: ClientSession) -> None:
        self._session = session

    async def list_tools(self) -> list[MCPToolSpec]:
        listed = await self._session.list_tools()
        return [
            MCPToolSpec(
                name=tool.name,
                description=tool.description or "",
                input_schema=dict(tool.input_schema or {"type": "object", "properties": {}}),
            )
            for tool in listed.tools
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> MCPToolOutcome:
        result = await self._session.call_tool(name, arguments)
        text = ""
        if result.content:
            first = result.content[0]
            text = getattr(first, "text", "") or str(first)
        structured = (
            dict(result.structured_content) if isinstance(result.structured_content, dict) else None
        )
        return MCPToolOutcome(
            is_error=bool(result.is_error),
            text=text,
            structured_content=structured,
        )


@asynccontextmanager
async def open_mcp_tool_session(
    app: FastAPI,
    bearer_token: str,
    *,
    mcp_path: str = "/mcp",
) -> AsyncIterator[MCPToolSession]:
    """Open a real authenticated Streamable HTTP MCP session against app's own /mcp route.

    Uses httpx2.ASGITransport (zero network hop, full real MCP protocol and auth).
    The bearer token is never logged or persisted in conversation state.
    """
    normalized_path = mcp_path if mcp_path.startswith("/") else f"/{mcp_path}"
    mcp_url = f"{INTERNAL_MCP_BASE_URL}{normalized_path}"
    transport = httpx2.ASGITransport(app=app)
    async with (
        httpx2.AsyncClient(
            transport=transport,
            base_url=INTERNAL_MCP_BASE_URL,
            headers={"Authorization": f"Bearer {bearer_token}"},
            timeout=30.0,
        ) as http_client,
        streamable_http_client(mcp_url, http_client=http_client) as (read_stream, write_stream),
        ClientSession(read_stream, write_stream) as session,
    ):
        await session.initialize()
        yield MCPToolSession(session)
