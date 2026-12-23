"""Idempotent PostgreSQL catalogue seeder for Twiggy Genie.

Run from backend/:
    uv run python -m scripts.seed

Loads original repository-root data/restaurants.json and data/dishes.json
independently of the caller's working directory, validates all records before
writing, converts integer INR prices to exact integer paise (price * 100),
upserts restaurants then dishes in a single transaction, and verifies persisted
records field-by-field before committing. Never truncates, drops, deletes, or
modifies source files.
"""

from __future__ import annotations

import json
import math
import os
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncSession

from app.commerce.models import VALID_VEG_TYPES, Dish, Restaurant
from app.config import EXPECTED_DB_DRIVER, PROJECT_ROOT, get_settings
from app.db import create_db_engine, create_session_factory, dispose_engine, run_async

DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
EXPECTED_RESTAURANT_COUNT = 120
EXPECTED_DISH_COUNT = 3000
UPSERT_BATCH_SIZE = 500

ALLOWED_SEED_HOSTS = {"127.0.0.1", "localhost"}
EXPECTED_SEED_PORT = 5434
EXPECTED_SEED_DATABASE = "twiggy_genie"
DOCKER_SEED_HOST = "db"
DOCKER_SEED_PORT = 5432

RESTAURANT_REQUIRED_FIELDS = (
    "id",
    "name",
    "city",
    "cuisine",
    "description",
    "lat",
    "lng",
    "rating",
    "open_hours",
    "is_open",
    "price_band",
)

DISH_REQUIRED_FIELDS = (
    "id",
    "restaurant_id",
    "name",
    "veg_type",
    "jain_friendly",
    "spice_level",
    "allergens",
    "price",
    "prep_minutes",
    "rating",
)


class SeedValidationError(ValueError):
    """Raised when source dataset files fail structural or domain validation."""


class SeedTargetError(RuntimeError):
    """Raised before writing when the database target fails local safety guards."""


class SeedVerificationError(RuntimeError):
    """Raised inside the transaction if persisted records diverge from source data."""


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_strict_real(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _require_non_blank_str(record: dict[str, Any], field: str, context: str) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise SeedValidationError(f"{context}: field '{field}' must be a non-blank string.")
    return value


def _parse_rating(value: Any, context: str) -> Decimal:
    if not _is_strict_real(value):
        raise SeedValidationError(f"{context}: field 'rating' must be a finite number.")
    try:
        rating = Decimal(str(value))
    except InvalidOperation:
        raise SeedValidationError(f"{context}: field 'rating' is not a valid decimal.") from None
    if not rating.is_finite() or rating < Decimal("0") or rating > Decimal("5"):
        raise SeedValidationError(f"{context}: field 'rating' must be between 0 and 5.")
    return rating


def validate_seed_target(url: URL, *, allow_docker_service: bool = False) -> URL:
    """Guard CLI seeding against unintended drivers, hosts, ports, or databases."""
    if url.drivername != EXPECTED_DB_DRIVER:
        raise SeedTargetError(
            f"Refusing to seed: unsupported driver; expected '{EXPECTED_DB_DRIVER}'."
        )
    is_docker_target = (
        allow_docker_service and url.host == DOCKER_SEED_HOST and url.port == DOCKER_SEED_PORT
    )
    if not is_docker_target:
        if url.host not in ALLOWED_SEED_HOSTS:
            raise SeedTargetError("Refusing to seed a non-local database host.")
        if url.port != EXPECTED_SEED_PORT:
            raise SeedTargetError(
                f"Refusing to seed unexpected port; expected {EXPECTED_SEED_PORT}."
            )
    if url.database != EXPECTED_SEED_DATABASE:
        raise SeedTargetError(
            f"Refusing to seed unexpected database; expected '{EXPECTED_SEED_DATABASE}'."
        )
    if url.query:
        raise SeedTargetError("Refusing to seed when URL query parameters are present.")
    return url


def _load_json_list(path: Path) -> list[Any]:
    if not path.exists():
        raise SeedValidationError(f"Required dataset file not found: {path.name}")
    if path.stat().st_size == 0:
        raise SeedValidationError(f"Required dataset file is empty: {path.name}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SeedValidationError(f"Failed to read {path.name}: {type(exc).__name__}") from None
    if not isinstance(payload, list):
        raise SeedValidationError(f"Expected top-level JSON array in {path.name}.")
    return payload


def load_catalogue_files(data_dir: Path = DEFAULT_DATA_DIR) -> tuple[list[Any], list[Any]]:
    """Read restaurants.json and dishes.json from data_dir without modifying them."""
    restaurants = _load_json_list(data_dir / "restaurants.json")
    dishes = _load_json_list(data_dir / "dishes.json")
    return restaurants, dishes


def validate_and_normalize_catalogue(
    raw_restaurants: Any,
    raw_dishes: Any,
    *,
    expected_restaurant_count: int | None = EXPECTED_RESTAURANT_COUNT,
    expected_dish_count: int | None = EXPECTED_DISH_COUNT,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate source records and return normalized rows ready for PostgreSQL upsert."""
    if not isinstance(raw_restaurants, list):
        raise SeedValidationError("Restaurants payload must be a list.")
    if not isinstance(raw_dishes, list):
        raise SeedValidationError("Dishes payload must be a list.")

    if expected_restaurant_count is not None and len(raw_restaurants) != expected_restaurant_count:
        raise SeedValidationError(
            f"Expected {expected_restaurant_count} restaurants, found {len(raw_restaurants)}."
        )
    if expected_dish_count is not None and len(raw_dishes) != expected_dish_count:
        raise SeedValidationError(
            f"Expected {expected_dish_count} dishes, found {len(raw_dishes)}."
        )

    restaurants: list[dict[str, Any]] = []
    restaurant_ids: set[str] = set()

    for idx, item in enumerate(raw_restaurants):
        ctx = f"restaurants[{idx}]"
        if not isinstance(item, dict):
            raise SeedValidationError(f"{ctx}: entry must be a JSON object.")
        missing = [field for field in RESTAURANT_REQUIRED_FIELDS if field not in item]
        if missing:
            raise SeedValidationError(f"{ctx}: missing required field(s): {missing}.")

        rid = _require_non_blank_str(item, "id", ctx)
        if rid in restaurant_ids:
            raise SeedValidationError(f"{ctx}: duplicate restaurant id '{rid}'.")
        restaurant_ids.add(rid)
        ctx = f"restaurant '{rid}'"

        name = _require_non_blank_str(item, "name", ctx)
        city = _require_non_blank_str(item, "city", ctx)
        cuisine = _require_non_blank_str(item, "cuisine", ctx)
        open_hours = _require_non_blank_str(item, "open_hours", ctx)

        description = item["description"]
        if not isinstance(description, str):
            raise SeedValidationError(f"{ctx}: field 'description' must be a string.")

        lat = item["lat"]
        if not _is_strict_real(lat) or not (-90.0 <= float(lat) <= 90.0):
            raise SeedValidationError(f"{ctx}: field 'lat' must be a finite number in -90..90.")

        lng = item["lng"]
        if not _is_strict_real(lng) or not (-180.0 <= float(lng) <= 180.0):
            raise SeedValidationError(f"{ctx}: field 'lng' must be a finite number in -180..180.")

        rating = _parse_rating(item["rating"], ctx)

        is_open = item["is_open"]
        if not isinstance(is_open, bool):
            raise SeedValidationError(f"{ctx}: field 'is_open' must be a boolean.")

        price_band = item["price_band"]
        if not _is_strict_int(price_band) or not (1 <= price_band <= 4):
            raise SeedValidationError(f"{ctx}: field 'price_band' must be an integer in 1..4.")

        restaurants.append(
            {
                "id": rid,
                "name": name,
                "city": city,
                "cuisine": cuisine,
                "description": description,
                "lat": float(lat),
                "lng": float(lng),
                "rating": rating,
                "open_hours": open_hours,
                "is_open": is_open,
                "price_band": price_band,
            }
        )

    dishes: list[dict[str, Any]] = []
    dish_ids: set[str] = set()

    for idx, item in enumerate(raw_dishes):
        ctx = f"dishes[{idx}]"
        if not isinstance(item, dict):
            raise SeedValidationError(f"{ctx}: entry must be a JSON object.")
        missing = [field for field in DISH_REQUIRED_FIELDS if field not in item]
        if missing:
            raise SeedValidationError(f"{ctx}: missing required field(s): {missing}.")

        did = _require_non_blank_str(item, "id", ctx)
        if did in dish_ids:
            raise SeedValidationError(f"{ctx}: duplicate dish id '{did}'.")
        dish_ids.add(did)
        ctx = f"dish '{did}'"

        restaurant_id = _require_non_blank_str(item, "restaurant_id", ctx)
        if restaurant_id not in restaurant_ids:
            raise SeedValidationError(f"{ctx}: unknown restaurant_id '{restaurant_id}'.")

        name = _require_non_blank_str(item, "name", ctx)

        veg_type = item["veg_type"]
        if not isinstance(veg_type, str) or veg_type not in VALID_VEG_TYPES:
            raise SeedValidationError(f"{ctx}: field 'veg_type' must be one of {VALID_VEG_TYPES}.")

        jain_friendly = item["jain_friendly"]
        if not isinstance(jain_friendly, bool):
            raise SeedValidationError(f"{ctx}: field 'jain_friendly' must be a boolean.")
        if jain_friendly and veg_type != "veg":
            raise SeedValidationError(
                f"{ctx}: non-vegetarian/egg dish cannot be marked jain_friendly=true."
            )

        spice_level = item["spice_level"]
        if not _is_strict_int(spice_level) or not (0 <= spice_level <= 5):
            raise SeedValidationError(f"{ctx}: field 'spice_level' must be an integer in 0..5.")

        allergens = item["allergens"]
        if not isinstance(allergens, list):
            raise SeedValidationError(f"{ctx}: field 'allergens' must be a list of strings.")
        for a_idx, tag in enumerate(allergens):
            if not isinstance(tag, str) or not tag.strip():
                raise SeedValidationError(f"{ctx}: allergens[{a_idx}] must be a non-blank string.")

        price = item["price"]
        if not _is_strict_int(price) or price <= 0:
            raise SeedValidationError(
                f"{ctx}: field 'price' must be a positive integer (INR rupees)."
            )
        price_paise = price * 100

        prep_minutes = item["prep_minutes"]
        if not _is_strict_int(prep_minutes) or prep_minutes < 0:
            raise SeedValidationError(
                f"{ctx}: field 'prep_minutes' must be a non-negative integer."
            )

        rating = _parse_rating(item["rating"], ctx)

        dishes.append(
            {
                "id": did,
                "restaurant_id": restaurant_id,
                "name": name,
                "veg_type": veg_type,
                "jain_friendly": jain_friendly,
                "spice_level": spice_level,
                "allergens": list(allergens),
                "price_paise": price_paise,
                "prep_minutes": prep_minutes,
                "rating": rating,
            }
        )

    return restaurants, dishes


def _batches(rows: list[dict[str, Any]], batch_size: int) -> list[list[dict[str, Any]]]:
    return [rows[i : i + batch_size] for i in range(0, len(rows), batch_size)]


async def upsert_catalogue(
    session: AsyncSession,
    restaurants: list[dict[str, Any]],
    dishes: list[dict[str, Any]],
    *,
    batch_size: int = UPSERT_BATCH_SIZE,
) -> None:
    """Upsert restaurants then dishes using batched PostgreSQL ON CONFLICT DO UPDATE."""
    restaurant_update_cols = (
        "name",
        "city",
        "cuisine",
        "description",
        "lat",
        "lng",
        "rating",
        "open_hours",
        "is_open",
        "price_band",
    )
    dish_update_cols = (
        "restaurant_id",
        "name",
        "veg_type",
        "jain_friendly",
        "spice_level",
        "allergens",
        "price_paise",
        "prep_minutes",
        "rating",
    )

    for chunk in _batches(restaurants, batch_size):
        stmt = pg_insert(Restaurant).values(chunk)
        stmt = stmt.on_conflict_do_update(
            index_elements=[Restaurant.id],
            set_={col: stmt.excluded[col] for col in restaurant_update_cols},
        )
        await session.execute(stmt)

    for chunk in _batches(dishes, batch_size):
        stmt = pg_insert(Dish).values(chunk)
        stmt = stmt.on_conflict_do_update(
            index_elements=[Dish.id],
            set_={col: stmt.excluded[col] for col in dish_update_cols},
        )
        await session.execute(stmt)


def _row_to_restaurant_dict(row: Restaurant) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "city": row.city,
        "cuisine": row.cuisine,
        "description": row.description,
        "lat": row.lat,
        "lng": row.lng,
        "rating": row.rating,
        "open_hours": row.open_hours,
        "is_open": row.is_open,
        "price_band": row.price_band,
    }


def _row_to_dish_dict(row: Dish) -> dict[str, Any]:
    return {
        "id": row.id,
        "restaurant_id": row.restaurant_id,
        "name": row.name,
        "veg_type": row.veg_type,
        "jain_friendly": row.jain_friendly,
        "spice_level": row.spice_level,
        "allergens": list(row.allergens),
        "price_paise": row.price_paise,
        "prep_minutes": row.prep_minutes,
        "rating": row.rating,
    }


async def verify_persisted_catalogue(
    session: AsyncSession,
    expected_restaurants: list[dict[str, Any]],
    expected_dishes: list[dict[str, Any]],
    *,
    require_exact_table_counts: bool = True,
) -> dict[str, Any]:
    """Compare normalized persisted records against source records and return summary stats."""
    r_stmt = select(Restaurant).order_by(Restaurant.id)
    d_stmt = select(Dish).order_by(Dish.id)
    if not require_exact_table_counts:
        r_stmt = r_stmt.where(Restaurant.id.in_([r["id"] for r in expected_restaurants]))
        d_stmt = d_stmt.where(Dish.id.in_([d["id"] for d in expected_dishes]))

    persisted_restaurants = (await session.execute(r_stmt)).scalars().all()
    persisted_dishes = (await session.execute(d_stmt)).scalars().all()

    expected_r_map = {r["id"]: r for r in expected_restaurants}
    persisted_r_map = {r.id: _row_to_restaurant_dict(r) for r in persisted_restaurants}
    if persisted_r_map != expected_r_map:
        raise SeedVerificationError("Persisted restaurants do not match normalized source records.")

    expected_d_map = {d["id"]: d for d in expected_dishes}
    persisted_d_map = {d.id: _row_to_dish_dict(d) for d in persisted_dishes}
    if persisted_d_map != expected_d_map:
        raise SeedVerificationError("Persisted dishes do not match normalized source records.")

    veg_counts = Counter(d.veg_type for d in persisted_dishes)
    distinct_allergens = sorted({tag for d in persisted_dishes for tag in d.allergens})
    dishes_per_r = Counter(d.restaurant_id for d in persisted_dishes)
    orphans = sum(1 for d in persisted_dishes if d.restaurant_id not in persisted_r_map)

    return {
        "restaurants": len(persisted_restaurants),
        "dishes": len(persisted_dishes),
        "open_restaurants": sum(1 for r in persisted_restaurants if r.is_open),
        "closed_restaurants": sum(1 for r in persisted_restaurants if not r.is_open),
        "dishes_per_restaurant_counts": dict(sorted(Counter(dishes_per_r.values()).items())),
        "veg_dishes": veg_counts["veg"],
        "nonveg_dishes": veg_counts["nonveg"],
        "egg_dishes": veg_counts["egg"],
        "jain_friendly_dishes": sum(1 for d in persisted_dishes if d.jain_friendly),
        "spice_level_zero": sum(1 for d in persisted_dishes if d.spice_level == 0),
        "empty_allergen_arrays": sum(1 for d in persisted_dishes if not d.allergens),
        "distinct_allergens": len(distinct_allergens),
        "allergen_tags": distinct_allergens,
        "min_price_paise": min(d.price_paise for d in persisted_dishes) if persisted_dishes else 0,
        "max_price_paise": max(d.price_paise for d in persisted_dishes) if persisted_dishes else 0,
        "orphan_dishes": orphans,
    }


async def seed_database(
    data_dir: Path = DEFAULT_DATA_DIR,
    *,
    allow_docker_service: bool = False,
) -> dict[str, Any]:
    """Validate source files, guard target DB, upsert atomically, and verify persisted rows."""
    raw_restaurants, raw_dishes = load_catalogue_files(data_dir)
    restaurants, dishes = validate_and_normalize_catalogue(raw_restaurants, raw_dishes)

    url = validate_seed_target(
        get_settings().get_database_url(),
        allow_docker_service=allow_docker_service,
    )
    engine = create_db_engine(url)
    try:
        session_factory = create_session_factory(engine)
        async with session_factory() as session, session.begin():
            await upsert_catalogue(session, restaurants, dishes)
            summary = await verify_persisted_catalogue(
                session,
                restaurants,
                dishes,
                require_exact_table_counts=True,
            )
    finally:
        await dispose_engine(engine)

    return summary


def main() -> int:
    allow_docker = "--allow-docker-db" in sys.argv[1:] or (
        os.environ.get("TWIGGY_ALLOW_DOCKER_SEED") == "1"
    )
    summary = run_async(seed_database(allow_docker_service=allow_docker))
    print("Catalogue seed completed and verified:")
    for key, value in summary.items():
        print(f"  {key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
