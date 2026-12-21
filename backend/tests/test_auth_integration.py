"""Opt-in PostgreSQL 16 integration tests for /api/eval/token and bearer auth.

Run explicitly from backend/:
    uv run python -m pytest -m integration -q

Creates isolated evaluation users and cleans up only those exact created test
UUIDs on exit. Never truncates tables or modifies seeded catalogue records.
"""

from __future__ import annotations

import statistics
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

import httpx
import pytest
from fastapi import Depends
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from app.auth import service as auth_service
from app.auth.dependencies import get_current_user
from app.auth.models import Profile, Session, User
from app.auth.schemas import AuthenticatedUser
from app.commerce.models import Dish, Restaurant
from app.config import MAX_BUDGET_INR, get_settings
from app.db import create_db_engine, create_session_factory, dispose_engine, run_async
from app.main import app as production_app
from app.main import create_app
from tests.test_db_integration import _get_guarded_local_url


async def _cleanup_users(session_factory, user_ids: list[uuid.UUID]) -> None:
    if not user_ids:
        return
    async with session_factory() as session, session.begin():
        await session.execute(delete(User).where(User.id.in_(user_ids)))


@pytest.mark.integration
def test_eval_token_contract_isolation_hashing_and_auth_states() -> None:
    """Verify full POST /api/eval/token and get_current_user flow against PG16."""
    url = _get_guarded_local_url()
    test_me_route = "/__test_auth_me"

    async def _exercise() -> None:
        assert test_me_route not in production_app.openapi()["paths"]
        created_user_ids: list[uuid.UUID] = []

        test_app = create_app(settings=get_settings())

        @test_app.get(test_me_route)
        async def _me(
            user: Annotated[AuthenticatedUser, Depends(get_current_user)],
        ) -> dict[str, object]:
            return {
                "user_id": str(user.user_id),
                "session_id": str(user.session_id),
                "is_eval": user.is_eval,
                "diet": user.diet,
                "allergens": user.allergens,
                "city": user.city,
                "address": user.address,
                "lat": user.lat,
                "lng": user.lng,
                "budget_paise": user.budget_paise,
                "profile_version": user.profile_version,
            }

        cleanup_engine = create_db_engine(url)
        cleanup_factory = create_session_factory(cleanup_engine)
        try:
            async with test_app.router.lifespan_context(test_app):
                transport = httpx.ASGITransport(app=test_app)
                async with httpx.AsyncClient(
                    transport=transport,
                    base_url="http://test",
                ) as client:
                    # Two identical requests must produce distinct users and tokens.
                    payload = {
                        "diet": "veg",
                        "allergens": ["Peanuts", "sesame", "peanut"],
                        "city": "bengaluru",
                        "budget": 500,
                    }
                    r1 = await client.post("/api/eval/token", json=payload)
                    r2 = await client.post("/api/eval/token", json=payload)

                    assert r1.status_code == 200
                    assert r2.status_code == 200
                    assert r1.headers.get("cache-control") == "no-store"
                    assert r2.headers.get("cache-control") == "no-store"
                    assert set(r1.json().keys()) == {"token"}
                    assert set(r2.json().keys()) == {"token"}

                    token_1 = r1.json()["token"]
                    token_2 = r2.json()["token"]
                    assert token_1 != token_2

                    # Distinct profile (default omitted budget=500, unknown allergen, jain).
                    r3 = await client.post(
                        "/api/eval/token",
                        json={
                            "diet": "jain",
                            "allergens": ["soya", "mustard"],
                            "city": "Mumbai",
                        },
                    )
                    assert r3.status_code == 200
                    token_3 = r3.json()["token"]

                    # Authenticate each token and verify isolation.
                    me1 = await client.get(
                        test_me_route, headers={"Authorization": f"Bearer {token_1}"}
                    )
                    me2 = await client.get(
                        test_me_route, headers={"Authorization": f"Bearer {token_2}"}
                    )
                    me3 = await client.get(
                        test_me_route, headers={"Authorization": f"Bearer {token_3}"}
                    )
                    assert me1.status_code == 200
                    assert me2.status_code == 200
                    assert me3.status_code == 200

                    u1, u2, u3 = me1.json(), me2.json(), me3.json()
                    created_user_ids.extend(
                        [
                            uuid.UUID(u1["user_id"]),
                            uuid.UUID(u2["user_id"]),
                            uuid.UUID(u3["user_id"]),
                        ]
                    )

                    assert u1["user_id"] != u2["user_id"]
                    assert u1["session_id"] != u2["session_id"]
                    assert u1["is_eval"] is True
                    assert u1["city"] == "Bengaluru"
                    assert u1["address"] == "Simulated evaluation address, Bengaluru"
                    assert u1["allergens"] == ["peanut", "sesame"]
                    assert u1["budget_paise"] == 50000
                    assert u1["profile_version"] == 1

                    assert u3["diet"] == "jain"
                    assert u3["city"] == "Mumbai"
                    assert u3["allergens"] == ["soy", "mustard"]
                    assert u3["budget_paise"] == 50000

                    # Verify median coordinates derived directly from Bengaluru catalogue rows.
                    async with cleanup_factory() as db:
                        blr_coords = (
                            await db.execute(
                                select(Restaurant.lat, Restaurant.lng).where(
                                    Restaurant.city == "Bengaluru"
                                )
                            )
                        ).all()
                        expected_lat = float(statistics.median(r.lat for r in blr_coords))
                        expected_lng = float(statistics.median(r.lng for r in blr_coords))
                        assert u1["lat"] == expected_lat
                        assert u1["lng"] == expected_lng

                        # Verify raw tokens are NOT stored anywhere in sessions table.
                        stored_hashes = (
                            (
                                await db.execute(
                                    select(Session.token_hash).where(
                                        Session.user_id.in_(created_user_ids)
                                    )
                                )
                            )
                            .scalars()
                            .all()
                        )
                        assert len(stored_hashes) == 3
                        for raw in (token_1, token_2, token_3):
                            assert raw not in stored_hashes
                            assert auth_service.hash_token(raw) in stored_hashes

                    # Missing, invalid, and malformed tokens must return 401 + WWW-Authenticate.
                    for headers in (
                        {},
                        {"Authorization": "Basic abc"},
                        {"Authorization": "Bearer "},
                        {"Authorization": "Bearer nonexistent_token_value"},
                    ):
                        res = await client.get(test_me_route, headers=headers)
                        assert res.status_code == 401
                        assert res.headers.get("www-authenticate") == "Bearer"

                    # Expired token returns 401.
                    async with cleanup_factory() as db, db.begin():
                        s1 = (
                            await db.execute(
                                select(Session).where(Session.id == uuid.UUID(u1["session_id"]))
                            )
                        ).scalar_one()
                        past = datetime.now(UTC) - timedelta(hours=2)
                        s1.created_at = past - timedelta(hours=1)
                        s1.expires_at = past
                    expired_res = await client.get(
                        test_me_route, headers={"Authorization": f"Bearer {token_1}"}
                    )
                    assert expired_res.status_code == 401
                    assert expired_res.headers.get("www-authenticate") == "Bearer"

                    # Revoked token returns 401.
                    async with cleanup_factory() as db, db.begin():
                        s2 = (
                            await db.execute(
                                select(Session).where(Session.id == uuid.UUID(u2["session_id"]))
                            )
                        ).scalar_one()
                        s2.revoked_at = datetime.now(UTC)
                    revoked_res = await client.get(
                        test_me_route, headers={"Authorization": f"Bearer {token_2}"}
                    )
                    assert revoked_res.status_code == 401
                    assert revoked_res.headers.get("www-authenticate") == "Bearer"

                    # Invalid requests must not create any partial user/profile/session records.
                    async with cleanup_factory() as db:
                        before_users = (await db.execute(select(func.count(User.id)))).scalar_one()
                        before_profiles = (
                            await db.execute(select(func.count(Profile.user_id)))
                        ).scalar_one()
                        before_sessions = (
                            await db.execute(select(func.count(Session.id)))
                        ).scalar_one()

                    bad_city = await client.post(
                        "/api/eval/token", json={"diet": "veg", "city": "Atlantis"}
                    )
                    assert bad_city.status_code == 422

                    bad_budget = await client.post(
                        "/api/eval/token",
                        json={"diet": "veg", "city": "Bengaluru", "budget": -100},
                    )
                    assert bad_budget.status_code == 422

                    overflow_budget = await client.post(
                        "/api/eval/token",
                        json={"diet": "veg", "city": "Bengaluru", "budget": MAX_BUDGET_INR + 1},
                    )
                    assert overflow_budget.status_code == 422

                    bad_extra = await client.post(
                        "/api/eval/token",
                        json={
                            "diet": "veg",
                            "city": "Bengaluru",
                            "user_id": str(uuid.uuid4()),
                        },
                    )
                    assert bad_extra.status_code == 422

                    async with cleanup_factory() as db:
                        assert (
                            await db.execute(select(func.count(User.id)))
                        ).scalar_one() == before_users
                        assert (
                            await db.execute(select(func.count(Profile.user_id)))
                        ).scalar_one() == before_profiles
                        assert (
                            await db.execute(select(func.count(Session.id)))
                        ).scalar_one() == before_sessions
        finally:
            await _cleanup_users(cleanup_factory, created_user_ids)
            await dispose_engine(cleanup_engine)

    run_async(_exercise())


@pytest.mark.integration
def test_eval_identity_creation_rolls_back_atomically_on_failure() -> None:
    """Confirm DB failure during profile/session creation leaves no orphan user row."""
    url = _get_guarded_local_url()

    async def _exercise() -> None:
        engine = create_db_engine(url)
        session_factory = create_session_factory(engine)
        try:
            async with session_factory() as db:
                before_users = (await db.execute(select(func.count(User.id)))).scalar_one()
                before_profiles = (
                    await db.execute(select(func.count(Profile.user_id)))
                ).scalar_one()
                before_sessions = (await db.execute(select(func.count(Session.id)))).scalar_one()

            # Force a DB constraint violation via invalid diet during Profile insertion.
            async with session_factory() as db:
                with pytest.raises(IntegrityError):
                    await auth_service.create_eval_identity(
                        db,
                        diet="invalid_diet",  # type: ignore[arg-type]
                        allergens=[],
                        city="Bengaluru",
                        budget_inr=500,
                    )

            async with session_factory() as db:
                assert (await db.execute(select(func.count(User.id)))).scalar_one() == before_users
                assert (
                    await db.execute(select(func.count(Profile.user_id)))
                ).scalar_one() == before_profiles
                assert (
                    await db.execute(select(func.count(Session.id)))
                ).scalar_one() == before_sessions
                # Catalogue remains untouched.
                assert (await db.execute(select(func.count(Restaurant.id)))).scalar_one() == 120
                assert (await db.execute(select(func.count(Dish.id)))).scalar_one() == 3000
        finally:
            await dispose_engine(engine)

    run_async(_exercise())
