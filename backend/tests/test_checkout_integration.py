"""Opt-in PostgreSQL 16 integration tests for cart edits, preview_order, and place_order.

Run explicitly from backend/:
    uv run python -m pytest -m integration -q

Uses synthetic restaurant/dish IDs and fresh eval users, cleaning up all test
records strictly by exact ID in finally. Never modifies seeded catalogue data.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import delete, func, select

from app.auth.models import Profile, User
from app.commerce import services as commerce_services
from app.commerce.models import Cart, CartItem, Confirmation, Dish, Order, Restaurant
from app.commerce.services import (
    AcknowledgementRequiredError,
    ConfirmationExpiredError,
    PricesChangedError,
    place_order,
    preview_order,
)
from app.config import get_settings
from app.db import create_db_engine, create_session_factory, dispose_engine, run_async
from app.main import create_app
from tests.test_db_integration import _get_guarded_local_url

SYNTH_RESTAURANTS = ("R_T04C_1", "R_T04C_2", "R_T04C_CLOSED")
SYNTH_DISHES = (
    "D_T04C_1",
    "D_T04C_2",
    "D_T04C_EXPENSIVE",
    "D_T04C_PEANUT",
    "D_T04C_NONVEG",
    "D_T04C_OTHER",
    "D_T04C_CLOSED",
)


async def _seed_synthetic_fixtures(session_factory) -> None:
    async with session_factory() as db, db.begin():
        db.add_all(
            [
                Restaurant(
                    id="R_T04C_1",
                    name="T04C Open One",
                    city="Bengaluru",
                    cuisine="South Indian",
                    description="Synthetic test fixture.",
                    lat=12.97,
                    lng=77.59,
                    rating=Decimal("4.5"),
                    open_hours="10:00-23:00",
                    is_open=True,
                    price_band=2,
                ),
                Restaurant(
                    id="R_T04C_2",
                    name="T04C Open Two",
                    city="Bengaluru",
                    cuisine="North Indian",
                    description="Synthetic test fixture.",
                    lat=12.98,
                    lng=77.60,
                    rating=Decimal("4.2"),
                    open_hours="10:00-23:00",
                    is_open=True,
                    price_band=2,
                ),
                Restaurant(
                    id="R_T04C_CLOSED",
                    name="T04C Closed",
                    city="Bengaluru",
                    cuisine="South Indian",
                    description="Synthetic closed fixture.",
                    lat=12.97,
                    lng=77.59,
                    rating=Decimal("4.0"),
                    open_hours="10:00-23:00",
                    is_open=False,
                    price_band=1,
                ),
            ]
        )
        await db.flush()
        db.add_all(
            [
                Dish(
                    id="D_T04C_1",
                    restaurant_id="R_T04C_1",
                    name="Veg Dosa",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=2,
                    allergens=[],
                    price_paise=20000,
                    prep_minutes=12,
                    rating=Decimal("4.4"),
                ),
                Dish(
                    id="D_T04C_2",
                    restaurant_id="R_T04C_1",
                    name="Jain Idli",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=0,
                    allergens=[],
                    price_paise=15000,
                    prep_minutes=10,
                    rating=Decimal("4.6"),
                ),
                Dish(
                    id="D_T04C_EXPENSIVE",
                    restaurant_id="R_T04C_1",
                    name="Office Combo",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=1,
                    allergens=[],
                    price_paise=250000,
                    prep_minutes=20,
                    rating=Decimal("4.8"),
                ),
                Dish(
                    id="D_T04C_PEANUT",
                    restaurant_id="R_T04C_1",
                    name="Peanut Poha",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=1,
                    allergens=["peanut"],
                    price_paise=18000,
                    prep_minutes=10,
                    rating=Decimal("4.0"),
                ),
                Dish(
                    id="D_T04C_NONVEG",
                    restaurant_id="R_T04C_1",
                    name="Chicken Curry",
                    veg_type="nonveg",
                    jain_friendly=False,
                    spice_level=3,
                    allergens=[],
                    price_paise=30000,
                    prep_minutes=18,
                    rating=Decimal("4.5"),
                ),
                Dish(
                    id="D_T04C_OTHER",
                    restaurant_id="R_T04C_2",
                    name="Dal Fry",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=2,
                    allergens=[],
                    price_paise=22000,
                    prep_minutes=14,
                    rating=Decimal("4.3"),
                ),
                Dish(
                    id="D_T04C_CLOSED",
                    restaurant_id="R_T04C_CLOSED",
                    name="Closed Idli",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=1,
                    allergens=[],
                    price_paise=10000,
                    prep_minutes=10,
                    rating=Decimal("4.0"),
                ),
            ]
        )


async def _cleanup_all(session_factory, user_ids: list[uuid.UUID]) -> None:
    async with session_factory() as db, db.begin():
        if user_ids:
            # orders.confirmation_id uses RESTRICT, so delete orders before users/confirmations.
            await db.execute(delete(Order).where(Order.user_id.in_(user_ids)))
            await db.execute(delete(User).where(User.id.in_(user_ids)))
        await db.execute(delete(Dish).where(Dish.id.in_(SYNTH_DISHES)))
        await db.execute(delete(Restaurant).where(Restaurant.id.in_(SYNTH_RESTAURANTS)))


async def _track_user_and_load(session_factory, raw_token: str, tracker: list[uuid.UUID]):
    from app.auth.service import authenticate_token

    async with session_factory() as db:
        authed = await authenticate_token(db, raw_token)
    tracker.append(authed.user_id)
    return authed


@pytest.mark.integration
def test_cart_edits_preview_place_order_invariants_and_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise all T04C cart edit, confirmation, high-value, price, policy, and lock rules."""
    url = _get_guarded_local_url()

    async def _exercise() -> None:
        created_user_ids: list[uuid.UUID] = []
        admin_engine = create_db_engine(url)
        admin_factory = create_session_factory(admin_engine)
        test_app = create_app(settings=get_settings())

        try:
            await _seed_synthetic_fixtures(admin_factory)
            async with test_app.router.lifespan_context(test_app):
                transport = httpx.ASGITransport(app=test_app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    # Issue two isolated users: A (veg, peanut, budget 500) and B (veg, budget 3000)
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
                                "diet": "veg",
                                "allergens": [],
                                "city": "Bengaluru",
                                "budget": 3000,
                            },
                        )
                    ).json()["token"]
                    user_a = await _track_user_and_load(admin_factory, tok_a, created_user_ids)
                    await _track_user_and_load(admin_factory, tok_b, created_user_ids)
                    ha = {"Authorization": f"Bearer {tok_a}"}
                    hb = {"Authorization": f"Bearer {tok_b}"}

                    # 1. Preview on empty cart rejected.
                    empty_prev = await client.post("/api/orders/preview", json={}, headers=ha)
                    assert empty_prev.status_code == 409
                    assert empty_prev.json()["detail"]["code"] == "CART_EMPTY"

                    # 2. Add item, update qty, failed replace retains original, valid replace works.
                    add_a = await client.post(
                        "/api/cart/items", json={"dish_id": "D_T04C_1", "quantity": 1}, headers=ha
                    )
                    assert add_a.status_code == 200
                    assert add_a.json()["version"] == 1

                    upd_a = await client.patch(
                        "/api/cart/items/D_T04C_1", json={"quantity": 2}, headers=ha
                    )
                    assert upd_a.status_code == 200
                    assert upd_a.json()["version"] == 2
                    assert upd_a.json()["item_count"] == 2

                    bad_upd = await client.patch(
                        "/api/cart/items/D_MISSING", json={"quantity": 2}, headers=ha
                    )
                    assert bad_upd.status_code == 404
                    assert bad_upd.json()["detail"]["code"] == "CART_ITEM_NOT_FOUND"

                    # Failed replace (allergen, closed, other restaurant) keeps D_T04C_1 intact.
                    for bad_new, expected_status, expected_code in (
                        ("D_T04C_PEANUT", 422, "ALLERGEN_CONFLICT"),
                        ("D_T04C_NONVEG", 422, "DIET_CONFLICT"),
                        ("D_T04C_CLOSED", 409, "RESTAURANT_CLOSED"),
                        ("D_T04C_OTHER", 409, "RESTAURANT_CONFLICT"),
                    ):
                        rep_fail = await client.post(
                            "/api/cart/items/D_T04C_1/replace",
                            json={"new_dish_id": bad_new, "quantity": 1},
                            headers=ha,
                        )
                        assert rep_fail.status_code == expected_status
                        assert rep_fail.json()["detail"]["code"] == expected_code

                    still_intact = (await client.get("/api/cart", headers=ha)).json()
                    assert still_intact["version"] == 2
                    assert still_intact["items"][0]["dish_id"] == "D_T04C_1"
                    assert still_intact["items"][0]["quantity"] == 2

                    # Successful replace bumps version once (2 -> 3).
                    rep_ok = await client.post(
                        "/api/cart/items/D_T04C_1/replace",
                        json={"new_dish_id": "D_T04C_2", "quantity": 1},
                        headers=ha,
                    )
                    assert rep_ok.status_code == 200
                    assert rep_ok.json()["version"] == 3
                    assert [i["dish_id"] for i in rep_ok.json()["items"]] == ["D_T04C_2"]

                    # Remove last item resets restaurant_id to NULL and bumps version (3 -> 4).
                    rem_ok = await client.delete("/api/cart/items/D_T04C_2", headers=ha)
                    assert rem_ok.status_code == 200
                    assert rem_ok.json()["items"] == []
                    assert rem_ok.json()["restaurant"] is None
                    assert rem_ok.json()["version"] == 4

                    # 3. Preview on closed restaurant rejected.
                    async with admin_factory() as db, db.begin():
                        c_a = (
                            await db.execute(select(Cart).where(Cart.user_id == user_a.user_id))
                        ).scalar_one()
                        c_a.restaurant_id = "R_T04C_CLOSED"
                        db.add(
                            CartItem(
                                id=uuid.uuid4(),
                                cart_id=c_a.id,
                                dish_id="D_T04C_CLOSED",
                                quantity=1,
                                unit_price_paise=10000,
                                created_at=datetime.now(UTC),
                                updated_at=datetime.now(UTC),
                            )
                        )
                    closed_prev = await client.post("/api/orders/preview", json={}, headers=ha)
                    assert closed_prev.status_code == 409
                    assert closed_prev.json()["detail"]["code"] == "RESTAURANT_CLOSED"

                    # Clear closed fixture item and add D_T04C_1 (Rs 200).
                    await client.delete("/api/cart/items/D_T04C_CLOSED", headers=ha)
                    await client.post(
                        "/api/cart/items", json={"dish_id": "D_T04C_1", "quantity": 1}, headers=ha
                    )

                    # 4. Expired confirmation (injectable clock) rejected.
                    past = datetime.now(UTC) - timedelta(minutes=10)
                    async with admin_factory() as db:
                        exp_prev = await preview_order(db, user_a, ttl_seconds=60, now=past)
                    async with admin_factory() as db:
                        with pytest.raises(ConfirmationExpiredError):
                            await place_order(db, user_a, exp_prev.confirmation_id)

                    # 5. Cart mutation after preview -> CONFIRMATION_STALE.
                    prev_stale = (
                        await client.post("/api/orders/preview", json={}, headers=ha)
                    ).json()
                    await client.patch("/api/cart/items/D_T04C_1", json={"quantity": 2}, headers=ha)
                    stale_place = await client.post(
                        "/api/orders",
                        json={"confirmation_id": prev_stale["confirmation_id"]},
                        headers=ha,
                    )
                    assert stale_place.status_code == 409
                    assert stale_place.json()["detail"]["code"] == "CONFIRMATION_STALE"

                    # 6. Price change after preview -> PRICES_CHANGED (confirmation not consumed).
                    prev_price = (
                        await client.post("/api/orders/preview", json={}, headers=ha)
                    ).json()
                    async with admin_factory() as db, db.begin():
                        d1 = await db.get(Dish, "D_T04C_1")
                        assert d1 is not None
                        d1.price_paise = 21000
                    async with admin_factory() as db:
                        with pytest.raises(PricesChangedError):
                            await place_order(db, user_a, uuid.UUID(prev_price["confirmation_id"]))
                    async with admin_factory() as db:
                        conf_row = await db.get(
                            Confirmation, uuid.UUID(prev_price["confirmation_id"])
                        )
                        assert conf_row is not None and conf_row.consumed_at is None
                    # Restore synthetic dish price.
                    async with admin_factory() as db, db.begin():
                        d1 = await db.get(Dish, "D_T04C_1")
                        assert d1 is not None
                        d1.price_paise = 20000

                    # 7. Profile allergen change after preview -> CONFIRMATION_STALE.
                    prev_pol = (
                        await client.post("/api/orders/preview", json={}, headers=ha)
                    ).json()
                    async with admin_factory() as db, db.begin():
                        p_a = await db.get(Profile, user_a.user_id)
                        assert p_a is not None
                        p_a.allergens = ["peanut", "dairy"]
                        p_a.version += 1
                    pol_place = await client.post(
                        "/api/orders",
                        json={"confirmation_id": prev_pol["confirmation_id"]},
                        headers=ha,
                    )
                    assert pol_place.status_code == 409
                    assert pol_place.json()["detail"]["code"] == "CONFIRMATION_STALE"

                    # 8. Profile budget acknowledgement flow (budget Rs 500, subtotal Rs 600).
                    await client.patch("/api/cart/items/D_T04C_1", json={"quantity": 3}, headers=ha)
                    b_unack = (await client.post("/api/orders/preview", json={}, headers=ha)).json()
                    assert b_unack["required_acknowledgements"] == ["budget_exceeded"]
                    assert b_unack["orderable"] is False
                    b_reject = await client.post(
                        "/api/orders",
                        json={"confirmation_id": b_unack["confirmation_id"]},
                        headers=ha,
                    )
                    assert b_reject.status_code == 409
                    assert b_reject.json()["detail"]["code"] == "PROFILE_BUDGET_APPROVAL_REQUIRED"

                    # Multi-user isolation: User B cannot place User A's confirmation.
                    b_steal = await client.post(
                        "/api/orders",
                        json={"confirmation_id": b_unack["confirmation_id"]},
                        headers=hb,
                    )
                    assert b_steal.status_code == 404
                    assert b_steal.json()["detail"]["code"] == "CONFIRMATION_INVALID"

                    # Acknowledged budget preview succeeds & consumes confirmation exactly once.
                    b_ack = (
                        await client.post(
                            "/api/orders/preview",
                            json={"acknowledge_budget_exceeded": True},
                            headers=ha,
                        )
                    ).json()
                    assert b_ack["orderable"] is True
                    order_res = await client.post(
                        "/api/orders",
                        json={"confirmation_id": b_ack["confirmation_id"]},
                        headers=ha,
                    )
                    assert order_res.status_code == 200
                    order_data = order_res.json()
                    assert order_data["status"] == "PLACED"
                    assert order_data["subtotal_paise"] == 60000
                    assert order_data["total_paise"] == 60000
                    assert order_data["subtotal_inr"] == 600
                    assert order_data["total_inr"] == 600

                    # Second place_order with same confirmation fails (consumed).
                    replay = await client.post(
                        "/api/orders",
                        json={"confirmation_id": b_ack["confirmation_id"]},
                        headers=ha,
                    )
                    assert replay.status_code == 409
                    assert replay.json()["detail"]["code"] == "CONFIRMATION_ALREADY_USED"

                    # Cart emptied and restaurant reset; User A can now order from R_T04C_2.
                    post_cart = (await client.get("/api/cart", headers=ha)).json()
                    assert post_cart["items"] == []
                    assert post_cart["restaurant"] is None

                    other_add = await client.post(
                        "/api/cart/items",
                        json={"dish_id": "D_T04C_OTHER", "quantity": 1},
                        headers=ha,
                    )
                    assert other_add.status_code == 200
                    assert other_add.json()["restaurant"]["id"] == "R_T04C_2"

                    # 9. High-value flow on User B (budget Rs 3000, subtotal Rs 2500 > Rs 2000).
                    await client.post(
                        "/api/cart/items",
                        json={"dish_id": "D_T04C_EXPENSIVE", "quantity": 1},
                        headers=hb,
                    )
                    hv_unack = (
                        await client.post("/api/orders/preview", json={}, headers=hb)
                    ).json()
                    assert hv_unack["required_acknowledgements"] == ["high_value"]
                    assert hv_unack["orderable"] is False
                    hv_reject = await client.post(
                        "/api/orders",
                        json={"confirmation_id": hv_unack["confirmation_id"]},
                        headers=hb,
                    )
                    assert hv_reject.status_code == 409
                    assert hv_reject.json()["detail"]["code"] == "HIGH_VALUE_APPROVAL_REQUIRED"

                    hv_ack = (
                        await client.post(
                            "/api/orders/preview",
                            json={"acknowledge_high_value": True},
                            headers=hb,
                        )
                    ).json()
                    assert hv_ack["orderable"] is True
                    hv_order = await client.post(
                        "/api/orders",
                        json={"confirmation_id": hv_ack["confirmation_id"]},
                        headers=hb,
                    )
                    assert hv_order.status_code == 200
                    assert hv_order.json()["total_paise"] == 250000

                    # 10. Atomic rollback on forced failure leaves no orphan order/confirmation.
                    await client.post(
                        "/api/cart/items",
                        json={"dish_id": "D_T04C_2", "quantity": 1},
                        headers=hb,
                    )
                    rb_prev = (await client.post("/api/orders/preview", json={}, headers=hb)).json()
                    async with admin_factory() as db:
                        before_orders = (
                            await db.execute(select(func.count(Order.id)))
                        ).scalar_one()

                    def _boom(*_args, **_kwargs):
                        raise AcknowledgementRequiredError(["forced_failure"])

                    with monkeypatch.context() as mp:
                        mp.setattr(commerce_services, "Order", _boom)
                        async with admin_factory() as db:
                            with pytest.raises(AcknowledgementRequiredError):
                                await place_order(
                                    db,
                                    await _get_user(admin_factory, tok_b),
                                    uuid.UUID(rb_prev["confirmation_id"]),
                                )

                    async with admin_factory() as db:
                        after_orders = (await db.execute(select(func.count(Order.id)))).scalar_one()
                        conf = await db.get(Confirmation, uuid.UUID(rb_prev["confirmation_id"]))
                        assert after_orders == before_orders
                        assert conf is not None and conf.consumed_at is None
        finally:
            await _cleanup_all(admin_factory, created_user_ids)
            await dispose_engine(admin_engine)

    run_async(_exercise())


async def _get_user(session_factory, raw_token: str):
    from app.auth.service import authenticate_token

    async with session_factory() as db:
        return await authenticate_token(db, raw_token)
