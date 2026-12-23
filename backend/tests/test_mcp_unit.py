"""Unit tests for MCP tool schemas, error mapping, auth rejection, and exact /mcp route."""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from app.commerce.services import (
    AcknowledgementRequiredError,
    CancellationTooLateError,
    ConfirmationExpiredError,
    OrderAlreadyTerminalError,
    PolicyViolationError,
    RestaurantClosedError,
    RestaurantConflictError,
)
from app.config import Settings
from app.main import create_app
from app.mcp.auth import get_authenticated_mcp_user
from app.mcp.schemas import build_error_payload, paise_to_mcp_inr
from app.mcp.server import EDIT_MCP_TOOLS, MANDATORY_MCP_TOOLS, MCP_TOOL_NAMES


def _collect_property_names(schema: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    props = schema.get("properties")
    if isinstance(props, dict):
        for key, value in props.items():
            names.add(key)
            if isinstance(value, dict):
                names.update(_collect_property_names(value))
    items = schema.get("items")
    if isinstance(items, dict):
        names.update(_collect_property_names(items))
    for combiner in ("anyOf", "oneOf", "allOf"):
        branches = schema.get(combiner)
        if isinstance(branches, list):
            for branch in branches:
                if isinstance(branch, dict):
                    names.update(_collect_property_names(branch))
    defs = schema.get("$defs")
    if isinstance(defs, dict):
        for sub_schema in defs.values():
            if isinstance(sub_schema, dict):
                names.update(_collect_property_names(sub_schema))
    return names


async def test_mcp_tool_list_and_typed_schemas() -> None:
    app = create_app(Settings(_env_file=None))
    tools = await app.state.mcp_server.list_tools()
    names = [tool.name for tool in tools]

    assert len(tools) == 11
    assert set(names) == set(MCP_TOOL_NAMES)
    assert set(MANDATORY_MCP_TOOLS).issubset(names)
    assert set(EDIT_MCP_TOOLS).issubset(names)

    for tool in tools:
        assert tool.description.strip()
        assert tool.input_schema is not None
        assert tool.input_schema.get("type") == "object"
        input_props = _collect_property_names(tool.input_schema)
        assert "user_id" not in input_props

        assert tool.output_schema is not None
        assert tool.output_schema.get("type") == "object"
        output_props = _collect_property_names(tool.output_schema)
        assert not any(prop.endswith("_paise") for prop in output_props)
        # Raw restaurant descriptions must never be exposed in MCP outputs.
        if tool.name in ("search_restaurants", "get_menu"):
            assert "description" not in output_props


def test_mcp_mounted_at_exact_path_without_mcp_mcp() -> None:
    app = create_app(Settings(_env_file=None))
    mcp_paths = [
        getattr(route, "path", None)
        for route in app.routes
        if "mcp" in str(getattr(route, "path", ""))
    ]
    assert mcp_paths == ["/mcp"]


def test_paise_to_mcp_inr_preserves_clean_numeric_values() -> None:
    assert paise_to_mcp_inr(0) == 0
    assert isinstance(paise_to_mcp_inr(0), int)
    assert paise_to_mcp_inr(45000) == 450
    assert isinstance(paise_to_mcp_inr(45000), int)
    assert paise_to_mcp_inr(200001) == 2000.01
    assert isinstance(paise_to_mcp_inr(200001), float)


def test_error_mapping_preserves_actionable_reason_codes() -> None:
    closed = build_error_payload(RestaurantClosedError("R013"))
    assert closed.code == "RESTAURANT_CLOSED"
    assert closed.reason_codes == ["RESTAURANT_CLOSED"]

    conflict = build_error_payload(RestaurantConflictError("R001", "R002"))
    assert conflict.code == "RESTAURANT_CONFLICT"
    assert conflict.current_restaurant_id == "R001"
    assert conflict.requested_restaurant_id == "R002"

    policy = build_error_payload(
        PolicyViolationError(
            code="ALLERGEN_CONFLICT",
            message="Contains peanut.",
            reason_codes=("DIET_INCOMPATIBLE", "ALLERGEN_CONFLICT"),
            declared_allergen_conflicts=("peanut",),
            unverifiable_allergens=("sesame",),
            allergen_note="Declared allergens checked only.",
        )
    )
    assert policy.reason_codes == ["DIET_INCOMPATIBLE", "ALLERGEN_CONFLICT"]
    assert policy.declared_allergen_conflicts == ["peanut"]
    assert policy.unverifiable_allergens == ["sesame"]
    assert policy.allergen_note == "Declared allergens checked only."

    expired = build_error_payload(ConfirmationExpiredError())
    assert expired.code == "CONFIRMATION_EXPIRED"

    acks = build_error_payload(AcknowledgementRequiredError(["budget_exceeded", "high_value"]))
    assert acks.code == "HIGH_VALUE_APPROVAL_REQUIRED"
    assert acks.missing_acknowledgements == ["budget_exceeded", "high_value"]

    late = build_error_payload(CancellationTooLateError("PREPARING"))
    assert late.code == "CANCELLATION_TOO_LATE"
    assert late.status == "PREPARING"

    terminal = build_error_payload(OrderAlreadyTerminalError("CANCELLED"))
    assert terminal.code == "ORDER_ALREADY_TERMINAL"
    assert terminal.status == "CANCELLED"


def test_mcp_auth_gate_rejects_unauthenticated_and_keeps_health_free() -> None:
    app = create_app(Settings(_env_file=None))
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok", "service": "twiggy-genie"}

        for headers in (
            {},
            {"Authorization": "Basic abc"},
            {"Authorization": "Bearer   "},
        ):
            resp = client.post("/mcp", headers=headers, json={})
            assert resp.status_code == 401
            assert resp.headers.get("www-authenticate") == "Bearer"

        # With valid bearer format but no DB configured, returns 503 (never touches MCP).
        no_db = client.post("/mcp", headers={"Authorization": "Bearer fake-token"}, json={})
        assert no_db.status_code == 503


def test_get_authenticated_mcp_user_rejects_missing_request_context() -> None:
    class _FakeRequestContext:
        request = None

    class _FakeCtx:
        request_context = _FakeRequestContext()

    with pytest.raises(ToolError) as exc_info:
        get_authenticated_mcp_user(_FakeCtx())  # type: ignore[arg-type]
    parsed = json.loads(str(exc_info.value))
    assert parsed["code"] == "UNAUTHORIZED"
    assert uuid.UUID  # keep import clean if extended later
