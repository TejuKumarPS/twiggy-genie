"""Per-request bearer authentication ASGI wrapper for the /mcp endpoint.

Validates Authorization: Bearer <token> using the existing app.auth.service
helpers before any request reaches the MCP StreamableHTTPSessionManager.
Binds both the resolved AuthenticatedUser (on request.state) and the SDK's
session principal (on scope['user']) so concurrent users and sessions are
strictly isolated without global mutable state.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser as SDKAuthenticatedUser
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver.context import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.datastructures import Headers
from starlette.types import Receive, Scope, Send

from app.auth.schemas import AuthenticatedUser
from app.auth.service import (
    AUTH_ERROR_MESSAGE,
    AuthenticationError,
    authenticate_token,
    parse_bearer_token,
)

if TYPE_CHECKING:
    from fastapi import FastAPI

MCP_USER_STATE_KEY = "twiggy_user"


async def _send_json_error(
    send: Send,
    status_code: int,
    error: str,
    description: str,
    *,
    www_authenticate: str | None = None,
) -> None:
    body = json.dumps({"error": error, "error_description": description}).encode("utf-8")
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    if www_authenticate is not None:
        headers.append((b"www-authenticate", www_authenticate.encode("ascii")))
    await send({"type": "http.response.start", "status": status_code, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class MCPAuthASGIApp:
    """ASGI endpoint mounted directly at /mcp that enforces per-request bearer auth."""

    def __init__(self, session_manager: StreamableHTTPSessionManager, app: FastAPI) -> None:
        self._session_manager = session_manager
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return

        headers = Headers(raw=list(scope.get("headers", [])))
        auth_header = headers.get("authorization")
        try:
            raw_token = parse_bearer_token(auth_header)
        except AuthenticationError:
            await _send_json_error(
                send,
                401,
                "invalid_token",
                AUTH_ERROR_MESSAGE,
                www_authenticate="Bearer",
            )
            return

        session_factory = self._app.state.db_session_factory
        if session_factory is None:
            await _send_json_error(
                send,
                503,
                "server_unavailable",
                "Database is not configured.",
            )
            return

        async with session_factory() as db:
            try:
                user = await authenticate_token(db, raw_token)
            except AuthenticationError:
                await db.rollback()
                await _send_json_error(
                    send,
                    401,
                    "invalid_token",
                    AUTH_ERROR_MESSAGE,
                    www_authenticate="Bearer",
                )
                return
            # End the read-only auth transaction immediately before entering MCP.
            await db.rollback()

        scoped_state = dict(scope.get("state") or {})
        scoped_state[MCP_USER_STATE_KEY] = user
        scope["state"] = scoped_state
        # Bind the SDK's session ownership check to both auth session ID and user ID
        # without storing the raw bearer token on the principal object.
        scope["user"] = SDKAuthenticatedUser(
            AccessToken(
                token="",
                client_id=str(user.session_id),
                scopes=[],
                subject=str(user.user_id),
            )
        )
        await self._session_manager.handle_request(scope, receive, send)


def get_authenticated_mcp_user(ctx: Context) -> AuthenticatedUser:
    """Retrieve the request-scoped AuthenticatedUser attached by MCPAuthASGIApp."""
    request = ctx.request_context.request
    if request is None:
        raise ToolError(
            json.dumps(
                {
                    "code": "UNAUTHORIZED",
                    "message": AUTH_ERROR_MESSAGE,
                    "reason_codes": ["UNAUTHORIZED"],
                }
            )
        )
    user = getattr(request.state, MCP_USER_STATE_KEY, None)
    if not isinstance(user, AuthenticatedUser):
        raise ToolError(
            json.dumps(
                {
                    "code": "UNAUTHORIZED",
                    "message": AUTH_ERROR_MESSAGE,
                    "reason_codes": ["UNAUTHORIZED"],
                }
            )
        )
    return user
