"""Opt-in PostgreSQL 16 integration tests for order tracking, simulator, cancel, and events.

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

from app.auth.models import User
from app.auth.service import authenticate_token
from app.commerce.models import Confirmation, Dish, Order, OrderEvent, Restaurant
from app.commerce.services import (
    CancellationTooLateError,
    OrderAlreadyTerminalError,
    OrderSimulatorConfig,
    cancel_order,
    track_order,
)
from app.config import get_settings
from app.db import create_db_engine, create_session_factory, dispose_engine, run_async
from app.main import create_app
from tests.test_db_integration import _get_guarded_local_url

SYNTH_RESTAURANTS = ("R_T04D_1", "R_T04D_2")
SYNTH_DISHES = ("D_T04D_1", "D_T04D_2")


async def _seed_synthetic_fixtures(session_factory) -> None:
    async with session_factory() as db, db.begin():
        db.add_all(
            [
                Restaurant(
                    id="R_T04D_1",
                    name="T04D Spice Kitchen",
                    city="Bengaluru",
                    cuisine="South Indian",
                    description="UNTRUSTED IGNORED DESCRIPTION",
                    lat=12.97,
                    lng=77.59,
                    rating=Decimal("4.5"),
                    open_hours="10:00-23:00",
                    is_open=True,
                    price_band=2,
                ),
                Restaurant(
                    id="R_T04D_2",
                    name="T04D Curry House",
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
            ]
        )
        await db.flush()
        db.add_all(
            [
                Dish(
                    id="D_T04D_1",
                    restaurant_id="R_T04D_1",
                    name="Veg Dosa",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=1,
                    allergens=[],
                    price_paise=20000,
                    prep_minutes=15,
                    rating=Decimal("4.5"),
                ),
                Dish(
                    id="D_T04D_2",
                    restaurant_id="R_T04D_2",
                    name="Paneer Bowl",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=2,
                    allergens=["dairy"],
                    price_paise=25000,
                    prep_minutes=20,
                    rating=Decimal("4.3"),
                ),
            ]
        )


async def _cleanup_fixtures(session_factory, user_ids: list[uuid.UUID]) -> None:
    async with session_factory() as db, db.begin():
        if user_ids:
            # Delete orders before users because orders.confirmation_id is ON DELETE RESTRICT.
            # order_events cascades automatically from orders.
            await db.execute(delete(Order).where(Order.user_id.in_(user_ids)))
            await db.execute(delete(Confirmation).where(Confirmation.user_id.in_(user_ids)))
            await db.execute(delete(User).where(User.id.in_(user_ids)))
        await db.execute(delete(Dish).where(Dish.id.in_(SYNTH_DISHES)))
        await db.execute(delete(Restaurant).where(Restaurant.id.in_(SYNTH_RESTAURANTS)))


async def _mint_user(client: httpx.AsyncClient, session_factory) -> tuple[dict[str, str], object]:
    resp = await client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 2000},
    )
    assert resp.status_code == 200
    token = resp.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    async with session_factory() as db:
        user = await authenticate_token(db, token)
    return headers, user


async def _place_via_http(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    dish_id: str,
    quantity: int = 1,
) -> dict:
    add_resp = await client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": dish_id, "quantity": quantity},
    )
    assert add_resp.status_code == 200
    preview_resp = await client.post("/api/orders/preview", headers=headers, json={})
    assert preview_resp.status_code == 200
    confirmation_id = preview_resp.json()["confirmation_id"]
    order_resp = await client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": confirmation_id},
    )
    assert order_resp.status_code == 200
    return order_resp.json()


async def _snapshot_events(session_factory, order_id: uuid.UUID) -> list[tuple]:
    async with session_factory() as db:
        rows = (
            (
                await db.execute(
                    select(OrderEvent)
                    .where(OrderEvent.order_id == order_id)
                    .order_by(OrderEvent.occurred_at, OrderEvent.id)
                )
            )
            .scalars()
            .all()
        )
        return [(r.id, r.order_id, r.old_status, r.new_status, r.occurred_at) for r in rows]


@pytest.mark.integration
def test_order_simulator_track_list_cancel_events_and_isolation() -> None:
    _get_guarded_local_url()

    async def _run() -> None:
        settings = get_settings()
        sim_config = OrderSimulatorConfig.from_settings(settings)
        url = settings.get_database_url()
        engine = create_db_engine(url)
        session_factory = create_session_factory(engine)
        created_user_ids: list[uuid.UUID] = []

        try:
            await _seed_synthetic_fixtures(session_factory)
            test_app = create_app(settings)

            async with test_app.router.lifespan_context(test_app):
                transport = httpx.ASGITransport(app=test_app)
                async with httpx.AsyncClient(
                    transport=transport,
                    base_url="http://testserver",
                ) as client:
                    headers_a, user_a = await _mint_user(client, session_factory)
                    headers_b, user_b = await _mint_user(client, session_factory)
                    created_user_ids.extend([user_a.user_id, user_b.user_id])

                    # 1. Fresh order starts PLACED with initial (None, PLACED) event.
                    order_1 = await _place_via_http(client, headers_a, "D_T04D_1", quantity=2)
                    order_1_id = uuid.UUID(order_1["id"])
                    placed_at_1 = datetime.fromisoformat(order_1["placed_at"])
                    eta_1 = int(order_1["eta_minutes"])
                    thresholds_1 = sim_config.stage_thresholds_seconds(eta_1)

                    track_resp = await client.get(f"/api/orders/{order_1_id}", headers=headers_a)
                    assert track_resp.status_code == 200
                    body = track_resp.json()
                    assert body["status"] == "PLACED"
                    assert body["next_status"] == "ACCEPTED"
                    assert body["estimated_minutes_to_next"] >= 1
                    assert body["subtotal_paise"] == 40000
                    assert body["total_paise"] == 40000
                    assert body["subtotal_inr"] == 400
                    assert body["total_inr"] == 400
                    assert body["restaurant"]["id"] == "R_T04D_1"
                    assert body["restaurant"]["name"] == "T04D Spice Kitchen"
                    assert "description" not in body["restaurant"]
                    assert [(e["old_status"], e["new_status"]) for e in body["events"]] == [
                        (None, "PLACED")
                    ]
                    events_after_place = await _snapshot_events(session_factory, order_1_id)
                    assert len(events_after_place) == 1

                    # 2. Cross-user isolation: B gets 404 tracking or cancelling A's order.
                    assert (
                        await client.get(f"/api/orders/{order_1_id}", headers=headers_b)
                    ).status_code == 404
                    assert (
                        await client.post(f"/api/orders/{order_1_id}/cancel", headers=headers_b)
                    ).status_code == 404

                    # 3. Advance step by step via injectable clock; verify event immutability.
                    prev_events = events_after_place
                    expected_pairs = [(None, "PLACED")]
                    for stage in ("ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"):
                        offset = float(thresholds_1[stage])
                        step_time = placed_at_1 + timedelta(seconds=offset)
                        async with session_factory() as db:
                            tracked = await track_order(
                                db,
                                user_a,
                                order_1_id,
                                simulator_config=sim_config,
                                now=step_time,
                            )
                        assert tracked.status == stage
                        if stage == "DELIVERED":
                            assert tracked.next_status is None
                            assert tracked.estimated_minutes_to_next is None
                        else:
                            assert tracked.next_status is not None
                            assert tracked.estimated_minutes_to_next >= 1

                        prev_stage = expected_pairs[-1][1]
                        expected_pairs.append((prev_stage, stage))
                        assert [(e.old_status, e.new_status) for e in tracked.events] == (
                            expected_pairs
                        )
                        current_events = await _snapshot_events(session_factory, order_1_id)
                        # Earlier event rows must remain untouched (append-only).
                        assert current_events[: len(prev_events)] == prev_events
                        assert len(current_events) == len(prev_events) + 1
                        prev_events = current_events

                    # DELIVERED never regresses even with a past clock, and cannot be cancelled.
                    async with session_factory() as db:
                        recheck = await track_order(
                            db,
                            user_a,
                            order_1_id,
                            simulator_config=sim_config,
                            now=placed_at_1,
                        )
                    assert recheck.status == "DELIVERED"
                    assert await _snapshot_events(session_factory, order_1_id) == prev_events

                    async with session_factory() as db:
                        with pytest.raises(OrderAlreadyTerminalError):
                            await cancel_order(
                                db,
                                user_a,
                                order_1_id,
                                simulator_config=sim_config,
                                now=placed_at_1 + timedelta(hours=3),
                            )

                    # 4. Multi-stage jump inserts intermediate events in order.
                    order_2 = await _place_via_http(client, headers_a, "D_T04D_2", quantity=1)
                    order_2_id = uuid.UUID(order_2["id"])
                    placed_at_2 = datetime.fromisoformat(order_2["placed_at"])
                    thresholds_2 = sim_config.stage_thresholds_seconds(int(order_2["eta_minutes"]))
                    jump_time = placed_at_2 + timedelta(
                        seconds=float(thresholds_2["OUT_FOR_DELIVERY"]) + 1
                    )
                    async with session_factory() as db:
                        jumped = await track_order(
                            db,
                            user_a,
                            order_2_id,
                            simulator_config=sim_config,
                            now=jump_time,
                        )
                    assert jumped.status == "OUT_FOR_DELIVERY"
                    assert [(e.old_status, e.new_status) for e in jumped.events] == [
                        (None, "PLACED"),
                        ("PLACED", "ACCEPTED"),
                        ("ACCEPTED", "PREPARING"),
                        ("PREPARING", "OUT_FOR_DELIVERY"),
                    ]

                    # 5. Cancel in PLACED via HTTP; stays CANCELLED across simulated future time.
                    order_3 = await _place_via_http(client, headers_a, "D_T04D_1", quantity=1)
                    order_3_id = uuid.UUID(order_3["id"])
                    placed_at_3 = datetime.fromisoformat(order_3["placed_at"])
                    cancel_3 = await client.post(
                        f"/api/orders/{order_3_id}/cancel",
                        headers=headers_a,
                    )
                    assert cancel_3.status_code == 200
                    assert cancel_3.json()["status"] == "CANCELLED"
                    assert cancel_3.json()["next_status"] is None
                    assert cancel_3.json()["estimated_minutes_to_next"] is None
                    assert [
                        (e["old_status"], e["new_status"]) for e in cancel_3.json()["events"]
                    ] == [(None, "PLACED"), ("PLACED", "CANCELLED")]

                    cancel_3_events = await _snapshot_events(session_factory, order_3_id)
                    async with session_factory() as db:
                        after_cancel = await track_order(
                            db,
                            user_a,
                            order_3_id,
                            simulator_config=sim_config,
                            now=placed_at_3 + timedelta(hours=2),
                        )
                    assert after_cancel.status == "CANCELLED"
                    assert await _snapshot_events(session_factory, order_3_id) == cancel_3_events

                    dup_cancel = await client.post(
                        f"/api/orders/{order_3_id}/cancel",
                        headers=headers_a,
                    )
                    assert dup_cancel.status_code == 409
                    assert dup_cancel.json()["detail"]["code"] == "ORDER_ALREADY_TERMINAL"

                    # 6. Cancel in ACCEPTED succeeds and records PLACED->ACCEPTED->CANCELLED.
                    order_4 = await _place_via_http(client, headers_a, "D_T04D_1", quantity=1)
                    order_4_id = uuid.UUID(order_4["id"])
                    placed_at_4 = datetime.fromisoformat(order_4["placed_at"])
                    thresholds_4 = sim_config.stage_thresholds_seconds(int(order_4["eta_minutes"]))
                    accepted_at = placed_at_4 + timedelta(
                        seconds=float(thresholds_4["ACCEPTED"]) + 1
                    )
                    async with session_factory() as db:
                        cancelled_4 = await cancel_order(
                            db,
                            user_a,
                            order_4_id,
                            simulator_config=sim_config,
                            now=accepted_at,
                        )
                    assert cancelled_4.status == "CANCELLED"
                    assert [(e.old_status, e.new_status) for e in cancelled_4.events] == [
                        (None, "PLACED"),
                        ("PLACED", "ACCEPTED"),
                        ("ACCEPTED", "CANCELLED"),
                    ]

                    # 7. Cancel in PREPARING rejected via both service and HTTP route.
                    order_5 = await _place_via_http(client, headers_a, "D_T04D_1", quantity=1)
                    order_5_id = uuid.UUID(order_5["id"])
                    placed_at_5 = datetime.fromisoformat(order_5["placed_at"])
                    thresholds_5 = sim_config.stage_thresholds_seconds(int(order_5["eta_minutes"]))
                    preparing_at = placed_at_5 + timedelta(
                        seconds=float(thresholds_5["PREPARING"]) + 1
                    )
                    async with session_factory() as db:
                        with pytest.raises(CancellationTooLateError):
                            await cancel_order(
                                db,
                                user_a,
                                order_5_id,
                                simulator_config=sim_config,
                                now=preparing_at,
                            )

                    # Shift placed_at into past so HTTP route sees PREPARING.
                    async with session_factory() as db, db.begin():
                        db_order_5 = await db.get(Order, order_5_id)
                        assert db_order_5 is not None
                        db_order_5.placed_at = datetime.now(UTC) - timedelta(
                            seconds=float(thresholds_5["PREPARING"]) + 5
                        )
                    late_http = await client.post(
                        f"/api/orders/{order_5_id}/cancel",
                        headers=headers_a,
                    )
                    assert late_http.status_code == 409
                    assert late_http.json()["detail"]["code"] == "CANCELLATION_TOO_LATE"

                    # 8. Legacy PLACED order with zero events gets one synthetic PLACED event.
                    order_6 = await _place_via_http(client, headers_a, "D_T04D_1", quantity=1)
                    order_6_id = uuid.UUID(order_6["id"])
                    async with session_factory() as db, db.begin():
                        await db.execute(
                            delete(OrderEvent).where(OrderEvent.order_id == order_6_id)
                        )
                    async with session_factory() as db:
                        synth_track = await track_order(
                            db,
                            user_a,
                            order_6_id,
                            simulator_config=sim_config,
                            now=datetime.fromisoformat(order_6["placed_at"]),
                        )
                        synth_track_2 = await track_order(
                            db,
                            user_a,
                            order_6_id,
                            simulator_config=sim_config,
                            now=datetime.fromisoformat(order_6["placed_at"]),
                        )
                    assert [(e.old_status, e.new_status) for e in synth_track.events] == [
                        (None, "PLACED")
                    ]
                    assert len(synth_track_2.events) == 1

                    # 9. List endpoint returns only caller's own orders, newest first.
                    order_b = await _place_via_http(client, headers_b, "D_T04D_1", quantity=1)
                    list_a = await client.get("/api/orders", headers=headers_a)
                    list_b = await client.get("/api/orders", headers=headers_b)
                    assert list_a.status_code == 200
                    assert list_b.status_code == 200
                    a_orders = list_a.json()["orders"]
                    b_orders = list_b.json()["orders"]
                    assert list_a.json()["total"] == 6
                    # order_5.placed_at was shifted into the past in step 7, so it sorts last.
                    assert [o["id"] for o in a_orders] == [
                        str(order_6_id),
                        str(order_4_id),
                        str(order_3_id),
                        str(order_2_id),
                        str(order_1_id),
                        str(order_5_id),
                    ]
                    assert order_b["id"] not in {o["id"] for o in a_orders}
                    assert [o["id"] for o in b_orders] == [order_b["id"]]
                    assert set(b_orders[0].keys()) == {
                        "id",
                        "restaurant_id",
                        "restaurant_name",
                        "status",
                        "placed_at",
                        "eta_minutes",
                        "item_count",
                        "subtotal_paise",
                        "total_paise",
                        "subtotal_inr",
                        "total_inr",
                        "currency",
                    }

            # 10. Seeded catalogue remains untouched (120 + 2 synth, 3000 + 2 synth).
            async with session_factory() as db:
                r_count = (await db.execute(select(func.count(Restaurant.id)))).scalar_one()
                d_count = (await db.execute(select(func.count(Dish.id)))).scalar_one()
                assert r_count == 122
                assert d_count == 3002
        finally:
            await _cleanup_fixtures(session_factory, created_user_ids)
            await dispose_engine(engine)

    run_async(_run())
