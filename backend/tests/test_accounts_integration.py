"""PostgreSQL 16 integration tests for real user accounts, profile versioning, and MCP."""

from __future__ import annotations

import uuid

import httpx2
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import delete, select

from app.auth.models import Profile, User
from app.commerce.models import Confirmation, Dish, Restaurant
from app.config import get_settings
from app.db import create_db_engine, create_session_factory, dispose_engine, run_async
from app.main import create_app

pytestmark = pytest.mark.integration

_BASE_URL = "http://127.0.0.1:8000"


async def _find_open_veg_dish(session_factory, city: str) -> str:
    async with session_factory() as db:
        dish_id = (
            await db.execute(
                select(Dish.id)
                .join(Restaurant, Restaurant.id == Dish.restaurant_id)
                .where(
                    Restaurant.city == city,
                    Restaurant.is_open.is_(True),
                    Dish.veg_type == "veg",
                    Dish.allergens == [],
                )
                .limit(1)
            )
        ).scalar_one()
        return str(dish_id)


def test_account_signup_profile_invalidation_mcp_and_logout() -> None:
    run_async(_run_account_lifecycle())


async def _run_account_lifecycle() -> None:
    settings = get_settings()
    engine = create_db_engine(settings.get_database_url())
    session_factory = create_session_factory(engine)
    app = create_app(settings)
    created_user_ids: list[uuid.UUID] = []

    unique_email = f"t12_{uuid.uuid4().hex[:10]}@example.com"
    password = "StrongAccountPassword!2026"

    try:
        async with app.router.lifespan_context(app):
            transport = httpx2.ASGITransport(app=app)
            async with httpx2.AsyncClient(transport=transport, base_url=_BASE_URL) as http:
                # 1. Signup creates user + profile + opaque bearer session (201, no-store)
                r_signup = await http.post(
                    "/api/auth/signup",
                    json={
                        "email": unique_email.upper(),
                        "password": password,
                        "display_name": "Test User",
                        "diet": "veg",
                        "allergens": ["Peanuts"],
                        "city": "bengaluru",
                        "budget": 600,
                    },
                )
                assert r_signup.status_code == 201
                assert r_signup.headers.get("cache-control") == "no-store"
                signup_body = r_signup.json()
                signup_token = signup_body["token"]
                user_obj = signup_body["user"]
                user_id = uuid.UUID(user_obj["id"])
                created_user_ids.append(user_id)

                assert user_obj["email"] == unique_email
                assert user_obj["display_name"] == "Test User"
                assert user_obj["is_eval"] is False
                assert "password_hash" not in user_obj
                assert user_obj["profile"]["diet"] == "veg"
                assert user_obj["profile"]["allergens"] == ["peanut"]
                assert user_obj["profile"]["city"] == "Bengaluru"
                assert user_obj["profile"]["budget"] == 600
                assert user_obj["profile"]["version"] == 1

                # Password hash is stored in DB as Argon2, never plaintext
                async with session_factory() as db:
                    db_user = (
                        await db.execute(select(User).where(User.id == user_id))
                    ).scalar_one()
                    assert db_user.password_hash is not None
                    assert db_user.password_hash.startswith("$argon2")
                    assert password not in db_user.password_hash

                # 2. Duplicate email -> 409 EMAIL_ALREADY_REGISTERED
                r_dup = await http.post(
                    "/api/auth/signup",
                    json={
                        "email": unique_email,
                        "password": password,
                        "diet": "veg",
                        "city": "Bengaluru",
                    },
                )
                assert r_dup.status_code == 409
                assert r_dup.json()["detail"]["code"] == "EMAIL_ALREADY_REGISTERED"

                # 3. GET /api/auth/me returns account + profile
                auth_headers = {"Authorization": f"Bearer {signup_token}"}
                r_me = await http.get("/api/auth/me", headers=auth_headers)
                assert r_me.status_code == 200
                assert r_me.json()["id"] == str(user_id)
                assert r_me.json()["profile"]["version"] == 1

                # 4. Pending confirmation invalidated when PUT /api/profile bumps version
                dish_id = await _find_open_veg_dish(session_factory, "Bengaluru")
                r_add = await http.post(
                    "/api/cart/items",
                    headers=auth_headers,
                    json={"dish_id": dish_id, "quantity": 1},
                )
                assert r_add.status_code in (200, 201)

                r_preview = await http.post(
                    "/api/orders/preview",
                    headers=auth_headers,
                    json={"acknowledge_budget_exceeded": True, "acknowledge_high_value": True},
                )
                assert r_preview.status_code == 200
                confirmation_id = r_preview.json()["confirmation_id"]

                r_upd = await http.put(
                    "/api/profile",
                    headers=auth_headers,
                    json={"budget": 900, "allergens": ["peanut", "dairy"]},
                )
                assert r_upd.status_code == 200
                upd_body = r_upd.json()
                assert upd_body["budget"] == 900
                assert upd_body["allergens"] == ["peanut", "dairy"]
                assert upd_body["version"] == 2

                r_place = await http.post(
                    "/api/orders",
                    headers=auth_headers,
                    json={"confirmation_id": confirmation_id},
                )
                assert r_place.status_code == 409
                assert "CONFIRMATION_STALE" in str(r_place.json())

                # 5. Signup-issued token can call a real Streamable HTTP /mcp tool
                async with (
                    httpx2.AsyncClient(
                        transport=transport,
                        base_url=_BASE_URL,
                        headers=auth_headers,
                        timeout=20.0,
                    ) as mcp_http,
                    streamable_http_client(f"{_BASE_URL}/mcp", http_client=mcp_http) as (
                        read_stream,
                        write_stream,
                    ),
                    ClientSession(read_stream, write_stream) as mcp_session,
                ):
                    await mcp_session.initialize()
                    res = await mcp_session.call_tool("search_restaurants", {"city": "Bengaluru"})
                    assert res.is_error is False

                # 6. Login succeeds and returns a fresh token
                r_login = await http.post(
                    "/api/auth/login",
                    json={"email": unique_email, "password": password},
                )
                assert r_login.status_code == 200
                assert r_login.headers.get("cache-control") == "no-store"
                login_token = r_login.json()["token"]
                assert login_token != signup_token

                # 7. Wrong password and unknown email return identical generic 401
                r_bad_pw = await http.post(
                    "/api/auth/login",
                    json={"email": unique_email, "password": "WrongPassword99"},
                )
                r_bad_email = await http.post(
                    "/api/auth/login",
                    json={"email": f"missing_{uuid.uuid4().hex}@example.com", "password": password},
                )
                assert r_bad_pw.status_code == 401
                assert r_bad_email.status_code == 401
                assert r_bad_pw.json() == r_bad_email.json()
                assert r_bad_pw.json()["detail"]["code"] == "INVALID_CREDENTIALS"

                # 8. Eval token flow unchanged (fresh user, NULL email/password_hash, cannot login)
                r_eval = await http.post(
                    "/api/eval/token",
                    json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
                )
                assert r_eval.status_code == 200
                assert list(r_eval.json().keys()) == ["token"]
                eval_me = await http.get(
                    "/api/auth/me",
                    headers={"Authorization": f"Bearer {r_eval.json()['token']}"},
                )
                assert eval_me.status_code == 200
                eval_uid = uuid.UUID(eval_me.json()["id"])
                created_user_ids.append(eval_uid)
                async with session_factory() as db:
                    eval_user = (
                        await db.execute(select(User).where(User.id == eval_uid))
                    ).scalar_one()
                    assert eval_user.is_eval is True
                    assert eval_user.email is None
                    assert eval_user.display_name is None
                    assert eval_user.password_hash is None
                    # Verify eval user profile stays intact
                    eval_prof = (
                        await db.execute(select(Profile).where(Profile.user_id == eval_uid))
                    ).scalar_one()
                    assert eval_prof.version == 1

                # 9. Logout revokes token across /api/auth/me, /api/chat, and /mcp
                r_logout = await http.post("/api/auth/logout", headers=auth_headers)
                assert r_logout.status_code == 204

                assert (await http.get("/api/auth/me", headers=auth_headers)).status_code == 401
                assert (
                    await http.post("/api/chat", headers=auth_headers, json={"message": "hello"})
                ).status_code == 401
                assert (await http.post("/mcp", headers=auth_headers, json={})).status_code == 401

                # Login token issued separately remains valid
                assert (
                    await http.get(
                        "/api/auth/me",
                        headers={"Authorization": f"Bearer {login_token}"},
                    )
                ).status_code == 200
    finally:
        if created_user_ids:
            async with session_factory() as db, db.begin():
                await db.execute(
                    delete(Confirmation).where(Confirmation.user_id.in_(created_user_ids))
                )
                await db.execute(delete(User).where(User.id.in_(created_user_ids)))
        await dispose_engine(engine)
