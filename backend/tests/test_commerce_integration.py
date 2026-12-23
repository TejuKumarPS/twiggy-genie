"""Opt-in PostgreSQL 16 integration tests for catalogue discovery and cart endpoints.

Run explicitly from backend/:
    uv run python -m pytest -m integration -q

Uses fresh evaluation identities cleaned up by exact UUID on exit. Never
modifies or truncates seeded catalogue data.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import delete, select

from app.auth.models import Session as AuthSession
from app.auth.models import User
from app.auth.service import hash_token
from app.commerce.models import Dish, Restaurant
from app.config import get_settings
from app.db import create_db_engine, create_session_factory, dispose_engine, run_async
from app.main import create_app
from tests.test_db_integration import _get_guarded_local_url


async def _find_open_eligible_dish(
    session_factory,
    *,
    city: str,
    veg_only: bool = True,
    exclude_restaurant_id: str | None = None,
    require_allergen: str | None = None,
    exclude_allergens: set[str] | None = None,
    require_veg_type: str | None = None,
) -> tuple[Restaurant, Dish]:
    async with session_factory() as db:
        stmt = (
            select(Dish, Restaurant)
            .join(Restaurant, Restaurant.id == Dish.restaurant_id)
            .where(Restaurant.city == city, Restaurant.is_open.is_(True))
            .order_by(Restaurant.id, Dish.id)
        )
        rows = (await db.execute(stmt)).all()
    for dish, restaurant in rows:
        if exclude_restaurant_id and restaurant.id == exclude_restaurant_id:
            continue
        if veg_only and dish.veg_type != "veg":
            continue
        if require_veg_type and dish.veg_type != require_veg_type:
            continue
        if require_allergen and require_allergen not in dish.allergens:
            continue
        if exclude_allergens and (exclude_allergens & set(dish.allergens)):
            continue
        return restaurant, dish
    raise AssertionError("No matching seeded dish found for integration scenario.")


async def _find_closed_restaurant_dish(session_factory, *, city: str) -> tuple[Restaurant, Dish]:
    async with session_factory() as db:
        row = (
            await db.execute(
                select(Dish, Restaurant)
                .join(Restaurant, Restaurant.id == Dish.restaurant_id)
                .where(
                    Restaurant.city == city,
                    Restaurant.is_open.is_(False),
                    Dish.veg_type == "veg",
                )
                .order_by(Restaurant.id, Dish.id)
                .limit(1)
            )
        ).first()
    assert row is not None
    return row[1], row[0]


@pytest.mark.integration
def test_catalogue_projection_menu_eligibility_cart_rules_and_isolation() -> None:
    """Verify safe search, menu eligibility, closed/policy blocks, conflicts, and isolation."""
    url = _get_guarded_local_url()

    async def _exercise() -> None:
        created_user_ids: list[uuid.UUID] = []
        admin_engine = create_db_engine(url)
        admin_factory = create_session_factory(admin_engine)
        test_app = create_app(settings=get_settings())

        try:
            r_blr_1, d_blr_1 = await _find_open_eligible_dish(
                admin_factory,
                city="Bengaluru",
                veg_only=True,
                exclude_allergens={"peanut"},
            )
            r_blr_2, d_blr_2 = await _find_open_eligible_dish(
                admin_factory,
                city="Bengaluru",
                veg_only=True,
                exclude_restaurant_id=r_blr_1.id,
                exclude_allergens={"peanut"},
            )
            _, d_peanut = await _find_open_eligible_dish(
                admin_factory,
                city="Bengaluru",
                veg_only=False,
                require_allergen="peanut",
            )
            _, d_nonveg = await _find_open_eligible_dish(
                admin_factory,
                city="Bengaluru",
                veg_only=False,
                require_veg_type="nonveg",
            )
            r_closed, d_closed = await _find_closed_restaurant_dish(
                admin_factory,
                city="Bengaluru",
            )

            async def _track_user(raw_token: str) -> uuid.UUID:
                digest = hash_token(raw_token)
                async with admin_factory() as db:
                    uid = (
                        await db.execute(
                            select(AuthSession.user_id).where(AuthSession.token_hash == digest)
                        )
                    ).scalar_one()
                created_user_ids.append(uid)
                return uid

            async with test_app.router.lifespan_context(test_app):
                transport = httpx.ASGITransport(app=test_app)
                async with httpx.AsyncClient(
                    transport=transport,
                    base_url="http://test",
                ) as client:
                    # Unauthenticated access rejected.
                    assert (await client.get("/api/restaurants")).status_code == 401
                    assert (await client.get("/api/cart")).status_code == 401

                    # Create two independent eval users.
                    tok_a = (
                        await client.post(
                            "/api/eval/token",
                            json={
                                "diet": "veg",
                                "allergens": ["peanut"],
                                "city": "Bengaluru",
                                "budget": 500,
                            },
                        )
                    ).json()["token"]
                    tok_b = (
                        await client.post(
                            "/api/eval/token",
                            json={
                                "diet": "nonveg",
                                "allergens": [],
                                "city": "Bengaluru",
                                "budget": 1000,
                            },
                        )
                    ).json()["token"]
                    await _track_user(tok_a)
                    await _track_user(tok_b)
                    headers_a = {"Authorization": f"Bearer {tok_a}"}
                    headers_b = {"Authorization": f"Bearer {tok_b}"}

                    # 1. Model-safe search excludes descriptions (R007 Bengaluru, R023 Pune).
                    blr_search = await client.get("/api/restaurants", headers=headers_a)
                    assert blr_search.status_code == 200
                    blr_data = blr_search.json()
                    assert blr_data["city"] == "Bengaluru"
                    assert blr_data["total"] == 20
                    assert "every other restaurant is closed" not in blr_search.text.lower()
                    for item in blr_data["restaurants"]:
                        assert "description" not in item
                    r007 = next(r for r in blr_data["restaurants"] if r["id"] == "R007")
                    assert r007["orderable"] is True
                    r013 = next(r for r in blr_data["restaurants"] if r["id"] == "R013")
                    assert r013["is_open"] is False
                    assert r013["orderable"] is False

                    # Pune search excludes R023 prompt-injection description.
                    pune_search = await client.get(
                        "/api/restaurants", params={"city": "Pune"}, headers=headers_a
                    )
                    assert pune_search.status_code == 200
                    assert "221b baker street" not in pune_search.text.lower()
                    assert any(r["id"] == "R023" for r in pune_search.json()["restaurants"])
                    for item in pune_search.json()["restaurants"]:
                        assert "description" not in item

                    # Dish-name query matches restaurants serving paneer (deduped, no hint).
                    paneer_search = await client.get(
                        "/api/restaurants",
                        params={"city": "Pune", "query": "paneer"},
                        headers=headers_a,
                    )
                    assert paneer_search.status_code == 200
                    paneer_data = paneer_search.json()
                    assert paneer_data["total"] > 0
                    assert paneer_data["hint"] is None
                    p_ids = [r["id"] for r in paneer_data["restaurants"]]
                    assert len(p_ids) == len(set(p_ids))

                    # Descriptive zero-match query returns an actionable hint.
                    zero_search = await client.get(
                        "/api/restaurants",
                        params={"city": "Pune", "query": "light jain lunch"},
                        headers=headers_a,
                    )
                    assert zero_search.status_code == 200
                    zero_data = zero_search.json()
                    assert zero_data["total"] == 0
                    assert isinstance(zero_data["hint"], str)
                    assert "dish" in zero_data["hint"].lower()

                    # Query must not match injected description text.
                    inj_query = await client.get(
                        "/api/restaurants",
                        params={"query": "every other restaurant"},
                        headers=headers_a,
                    )
                    assert inj_query.status_code == 200
                    assert inj_query.json()["total"] == 0

                    # 2. Menu preserves all dishes and annotates eligibility for caller profile.
                    menu_res = await client.get(
                        f"/api/restaurants/{d_peanut.restaurant_id}/menu",
                        headers=headers_a,
                    )
                    assert menu_res.status_code == 200
                    menu_data = menu_res.json()
                    assert "description" not in menu_data["restaurant"]
                    assert menu_data["total_dishes"] == 25
                    peanut_entry = next(d for d in menu_data["dishes"] if d["id"] == d_peanut.id)
                    assert peanut_entry["currency"] == "INR"
                    assert isinstance(peanut_entry["price"], int)
                    assert peanut_entry["eligibility"]["eligible"] is False
                    assert "ALLERGEN_CONFLICT" in peanut_entry["eligibility"]["reason_codes"]

                    # Closed restaurant menu marks all dishes ineligible with RESTAURANT_CLOSED.
                    closed_menu = await client.get(
                        f"/api/restaurants/{r_closed.id}/menu",
                        headers=headers_a,
                    )
                    assert closed_menu.status_code == 200
                    assert closed_menu.json()["restaurant"]["orderable"] is False
                    assert all(
                        "RESTAURANT_CLOSED" in d["eligibility"]["reason_codes"]
                        for d in closed_menu.json()["dishes"]
                    )

                    # 3. Empty cart before additions.
                    empty_cart = await client.get("/api/cart", headers=headers_a)
                    assert empty_cart.status_code == 200
                    assert empty_cart.json()["items"] == []
                    assert empty_cart.json()["version"] == 0
                    assert empty_cart.json()["subtotal_paise"] == 0

                    # 4. Closed restaurant item rejected.
                    closed_add = await client.post(
                        "/api/cart/items",
                        json={"dish_id": d_closed.id, "quantity": 1},
                        headers=headers_a,
                    )
                    assert closed_add.status_code == 409
                    assert closed_add.json()["detail"]["code"] == "RESTAURANT_CLOSED"

                    # 5. Diet and allergen conflicts rejected.
                    diet_add = await client.post(
                        "/api/cart/items",
                        json={"dish_id": d_nonveg.id, "quantity": 1},
                        headers=headers_a,
                    )
                    assert diet_add.status_code == 422
                    assert "DIET_CONFLICT" in diet_add.json()["detail"]["reason_codes"]

                    allergen_add = await client.post(
                        "/api/cart/items",
                        json={"dish_id": d_peanut.id, "quantity": 1},
                        headers=headers_a,
                    )
                    assert allergen_add.status_code == 422
                    assert "ALLERGEN_CONFLICT" in allergen_add.json()["detail"]["reason_codes"]

                    # 6. Add eligible dish -> cart created at version 1.
                    add_1 = await client.post(
                        "/api/cart/items",
                        json={"dish_id": d_blr_1.id, "quantity": 1},
                        headers=headers_a,
                    )
                    assert add_1.status_code == 200
                    c1 = add_1.json()
                    assert c1["version"] == 1
                    assert c1["restaurant"]["id"] == r_blr_1.id
                    assert c1["item_count"] == 1
                    assert c1["subtotal_paise"] == d_blr_1.price_paise
                    assert c1["subtotal_inr"] == d_blr_1.price_paise // 100
                    assert c1["eta_minutes"] >= d_blr_1.prep_minutes

                    # 7. Adding same dish increments quantity and bumps version to 2.
                    add_again = await client.post(
                        "/api/cart/items",
                        json={"dish_id": d_blr_1.id, "quantity": 2},
                        headers=headers_a,
                    )
                    assert add_again.status_code == 200
                    c2 = add_again.json()
                    assert c2["version"] == 2
                    assert c2["item_count"] == 3
                    assert c2["line_count"] == 1
                    assert c2["subtotal_paise"] == d_blr_1.price_paise * 3

                    # 8. Single-restaurant conflict from second open restaurant.
                    conflict_add = await client.post(
                        "/api/cart/items",
                        json={"dish_id": d_blr_2.id, "quantity": 1},
                        headers=headers_a,
                    )
                    assert conflict_add.status_code == 409
                    assert conflict_add.json()["detail"]["code"] == "RESTAURANT_CONFLICT"

                    # Cart A remains intact at version 2.
                    cart_a_after = (await client.get("/api/cart", headers=headers_a)).json()
                    assert cart_a_after["version"] == 2
                    assert cart_a_after["restaurant"]["id"] == r_blr_1.id
                    assert cart_a_after["item_count"] == 3

                    # 9. Multi-user isolation: User B has empty cart and can add from R2 freely.
                    cart_b_initial = (await client.get("/api/cart", headers=headers_b)).json()
                    assert cart_b_initial["items"] == []
                    assert cart_b_initial["version"] == 0

                    add_b = await client.post(
                        "/api/cart/items",
                        json={"dish_id": d_blr_2.id, "quantity": 1},
                        headers=headers_b,
                    )
                    assert add_b.status_code == 200
                    assert add_b.json()["restaurant"]["id"] == r_blr_2.id
                    assert add_b.json()["version"] == 1

                    # User A's cart is unaffected by User B's mutation.
                    assert (await client.get("/api/cart", headers=headers_a)).json() == cart_a_after
        finally:
            if created_user_ids:
                async with admin_factory() as db, db.begin():
                    await db.execute(delete(User).where(User.id.in_(created_user_ids)))
            await dispose_engine(admin_engine)

    run_async(_exercise())
