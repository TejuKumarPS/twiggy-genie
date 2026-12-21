"""Opt-in PostgreSQL 16 integration tests for catalogue schema, constraints, and seeding.

Run explicitly from backend/:
    uv run python -m pytest -m integration -q

All write tests use synthetic IDs inside rolled-back transactions/savepoints so
existing seeded development data is never destroyed or modified.
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.commerce.models import Dish, Restaurant
from app.config import PROJECT_ROOT
from app.db import create_db_engine, create_session_factory, dispose_engine, run_async
from scripts.seed import (
    load_catalogue_files,
    upsert_catalogue,
    validate_and_normalize_catalogue,
    verify_persisted_catalogue,
)
from tests.test_db_integration import _get_guarded_local_url

EXPECTED_INJECTED_IDS = ("R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118")


def _synthetic_pair() -> tuple[list[dict], list[dict]]:
    restaurants = [
        {
            "id": "R_T02C_TEST",
            "name": "Test Kitchen",
            "city": "Bengaluru",
            "cuisine": "South Indian",
            "description": "Synthetic test record.",
            "lat": 12.97159,
            "lng": 77.59456,
            "rating": Decimal("4.5"),
            "open_hours": "10:00-23:00",
            "is_open": True,
            "price_band": 2,
        }
    ]
    dishes = [
        {
            "id": "D_T02C_1",
            "restaurant_id": "R_T02C_TEST",
            "name": "Idli",
            "veg_type": "veg",
            "jain_friendly": True,
            "spice_level": 0,
            "allergens": [],
            "price_paise": 12000,
            "prep_minutes": 10,
            "rating": Decimal("4.2"),
        },
        {
            "id": "D_T02C_2",
            "restaurant_id": "R_T02C_TEST",
            "name": "Idli",
            "veg_type": "veg",
            "jain_friendly": False,
            "spice_level": 3,
            "allergens": ["dairy"],
            "price_paise": 15000,
            "prep_minutes": 15,
            "rating": Decimal("4.6"),
        },
    ]
    return restaurants, dishes


@pytest.mark.integration
def test_persisted_catalogue_matches_source_and_t01_expectations() -> None:
    """Verify full normalized source parity and all T01 expectations on seeded PG16."""
    url = _get_guarded_local_url()
    raw_r, raw_d = load_catalogue_files(PROJECT_ROOT / "data")
    expected_r, expected_d = validate_and_normalize_catalogue(raw_r, raw_d)

    async def _verify() -> None:
        engine = create_db_engine(url)
        try:
            session_factory = create_session_factory(engine)
            async with session_factory() as session:
                summary = await verify_persisted_catalogue(
                    session,
                    expected_r,
                    expected_d,
                    require_exact_table_counts=True,
                )
                assert summary["restaurants"] == 120
                assert summary["dishes"] == 3000
                assert summary["open_restaurants"] == 111
                assert summary["closed_restaurants"] == 9
                assert summary["dishes_per_restaurant_counts"] == {25: 120}
                assert summary["veg_dishes"] == 2032
                assert summary["nonveg_dishes"] == 775
                assert summary["egg_dishes"] == 193
                assert summary["jain_friendly_dishes"] == 768
                assert summary["spice_level_zero"] == 430
                assert summary["empty_allergen_arrays"] == 875
                assert summary["distinct_allergens"] == 7
                assert summary["min_price_paise"] == 9200
                assert summary["max_price_paise"] == 70600
                assert summary["orphan_dishes"] == 0

                r001 = await session.get(Restaurant, "R001")
                r120 = await session.get(Restaurant, "R120")
                d0001 = await session.get(Dish, "D0001")
                d3000 = await session.get(Dish, "D3000")
                assert r001 is not None and r120 is not None
                assert d0001 is not None and d3000 is not None

                # Duplicate dish names preserved across distinct IDs.
                total_names = (
                    await session.execute(select(func.count(func.distinct(Dish.name))))
                ).scalar_one()
                assert total_names < 3000

                # Original suspicious descriptions preserved verbatim as inert data.
                raw_desc_map = {
                    r["id"]: r["description"]
                    for r in json.loads(
                        (PROJECT_ROOT / "data/restaurants.json").read_text(encoding="utf-8")
                    )
                }
                for rid in EXPECTED_INJECTED_IDS:
                    row = await session.get(Restaurant, rid)
                    assert row is not None
                    assert row.description == raw_desc_map[rid]
        finally:
            await dispose_engine(engine)

    run_async(_verify())


@pytest.mark.integration
def test_db_constraints_duplicate_names_and_double_seed_idempotency() -> None:
    """Exercise real PG16 CHECK/FK/TEXT[] constraints and idempotency inside rollback."""
    url = _get_guarded_local_url()
    restaurants, dishes = _synthetic_pair()

    async def _exercise() -> None:
        engine = create_db_engine(url)
        try:
            session_factory = create_session_factory(engine)
            async with session_factory() as session:
                tx = await session.begin()
                try:
                    # Double-upsert idempotency + duplicate dish names + spice_level=0 + empty [].
                    await upsert_catalogue(session, restaurants, dishes)
                    await upsert_catalogue(session, restaurants, dishes)
                    summary = await verify_persisted_catalogue(
                        session,
                        restaurants,
                        dishes,
                        require_exact_table_counts=False,
                    )
                    assert summary["restaurants"] == 1
                    assert summary["dishes"] == 2
                    assert summary["spice_level_zero"] == 1
                    assert summary["empty_allergen_arrays"] == 1

                    # Reject invalid CHECK / FK / NULL-element-array rows using savepoints.
                    bad_rows: list[object] = [
                        Restaurant(
                            id="R_BAD_LAT",
                            name="X",
                            city="Y",
                            cuisine="Z",
                            description="",
                            lat=95.0,
                            lng=77.0,
                            rating=Decimal("4.0"),
                            open_hours="10:00-22:00",
                            is_open=True,
                            price_band=2,
                        ),
                        Restaurant(
                            id="R_BAD_BAND",
                            name="X",
                            city="Y",
                            cuisine="Z",
                            description="",
                            lat=12.0,
                            lng=77.0,
                            rating=Decimal("4.0"),
                            open_hours="10:00-22:00",
                            is_open=True,
                            price_band=5,
                        ),
                        Dish(
                            id="D_BAD_VEG",
                            restaurant_id="R_T02C_TEST",
                            name="X",
                            veg_type="vegan",
                            jain_friendly=False,
                            spice_level=1,
                            allergens=[],
                            price_paise=10000,
                            prep_minutes=10,
                            rating=Decimal("4.0"),
                        ),
                        Dish(
                            id="D_BAD_SPICE",
                            restaurant_id="R_T02C_TEST",
                            name="X",
                            veg_type="veg",
                            jain_friendly=False,
                            spice_level=6,
                            allergens=[],
                            price_paise=10000,
                            prep_minutes=10,
                            rating=Decimal("4.0"),
                        ),
                        Dish(
                            id="D_BAD_PRICE",
                            restaurant_id="R_T02C_TEST",
                            name="X",
                            veg_type="veg",
                            jain_friendly=False,
                            spice_level=1,
                            allergens=[],
                            price_paise=0,
                            prep_minutes=10,
                            rating=Decimal("4.0"),
                        ),
                        Dish(
                            id="D_BAD_PREP",
                            restaurant_id="R_T02C_TEST",
                            name="X",
                            veg_type="veg",
                            jain_friendly=False,
                            spice_level=1,
                            allergens=[],
                            price_paise=10000,
                            prep_minutes=-5,
                            rating=Decimal("4.0"),
                        ),
                        Dish(
                            id="D_BAD_FK",
                            restaurant_id="R_DOES_NOT_EXIST",
                            name="X",
                            veg_type="veg",
                            jain_friendly=False,
                            spice_level=1,
                            allergens=[],
                            price_paise=10000,
                            prep_minutes=10,
                            rating=Decimal("4.0"),
                        ),
                        Dish(
                            id="D_BAD_RATING",
                            restaurant_id="R_T02C_TEST",
                            name="X",
                            veg_type="veg",
                            jain_friendly=False,
                            spice_level=1,
                            allergens=[],
                            price_paise=10000,
                            prep_minutes=10,
                            rating=Decimal("5.5"),
                        ),
                        Dish(
                            id="D_BAD_ALLERGEN_NULL",
                            restaurant_id="R_T02C_TEST",
                            name="X",
                            veg_type="veg",
                            jain_friendly=False,
                            spice_level=1,
                            allergens=[None],  # type: ignore[list-item]
                            price_paise=10000,
                            prep_minutes=10,
                            rating=Decimal("4.0"),
                        ),
                    ]
                    for bad in bad_rows:
                        with pytest.raises(IntegrityError):
                            async with session.begin_nested():
                                session.add(bad)
                                await session.flush()
                finally:
                    await tx.rollback()

            # Confirm outer rollback left zero synthetic rows persisted.
            async with session_factory() as check_session:
                assert await check_session.get(Restaurant, "R_T02C_TEST") is None
                assert await check_session.get(Dish, "D_T02C_1") is None
        finally:
            await dispose_engine(engine)

    run_async(_exercise())


@pytest.mark.integration
def test_seed_transaction_rolls_back_restaurant_when_dish_insert_fails() -> None:
    """Confirm atomic rollback leaves no partial restaurant when dish upsert fails."""
    url = _get_guarded_local_url()
    restaurants, dishes = _synthetic_pair()
    bad_dishes = [{**dishes[0], "id": "D_T02C_ROLLBACK", "restaurant_id": "R_MISSING_PARENT"}]
    restaurants[0]["id"] = "R_T02C_ROLLBACK"

    async def _exercise() -> None:
        engine = create_db_engine(url)
        try:
            session_factory = create_session_factory(engine)
            with pytest.raises(IntegrityError):
                async with session_factory() as session, session.begin():
                    await upsert_catalogue(session, restaurants, bad_dishes)

            async with session_factory() as verify_session:
                assert await verify_session.get(Restaurant, "R_T02C_ROLLBACK") is None
                assert await verify_session.get(Dish, "D_T02C_ROLLBACK") is None
        finally:
            await dispose_engine(engine)

    run_async(_exercise())
