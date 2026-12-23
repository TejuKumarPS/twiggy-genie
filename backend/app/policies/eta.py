"""Deterministic Haversine distance and delivery ETA calculations."""

from __future__ import annotations

import math
from collections.abc import Sequence

EARTH_RADIUS_KM = 6371.0
DEFAULT_TRAVEL_SPEED_KMPH = 25.0


def _validate_finite_real(
    value: object,
    *,
    name: str,
    min_value: float | None = None,
    max_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number.")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be a finite number.")
    if strictly_positive and numeric <= 0.0:
        raise ValueError(f"{name} must be positive.")
    if min_value is not None and numeric < min_value:
        raise ValueError(f"{name} must be >= {min_value}.")
    if max_value is not None and numeric > max_value:
        raise ValueError(f"{name} must be <= {max_value}.")
    return numeric


def _validate_prep_minutes(prep_minutes: object) -> int:
    if isinstance(prep_minutes, bool) or not isinstance(prep_minutes, int) or prep_minutes < 0:
        raise ValueError("prep_minutes must be a non-negative integer.")
    return prep_minutes


def haversine_distance_km(
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
) -> float:
    """Compute great-circle Haversine distance in kilometres with validated coordinates."""
    v_lat1 = _validate_finite_real(lat1, name="lat1", min_value=-90.0, max_value=90.0)
    v_lng1 = _validate_finite_real(lng1, name="lng1", min_value=-180.0, max_value=180.0)
    v_lat2 = _validate_finite_real(lat2, name="lat2", min_value=-90.0, max_value=90.0)
    v_lng2 = _validate_finite_real(lng2, name="lng2", min_value=-180.0, max_value=180.0)

    if v_lat1 == v_lat2 and v_lng1 == v_lng2:
        return 0.0

    dlat = math.radians(v_lat2 - v_lat1)
    dlng = math.radians(v_lng2 - v_lng1)
    sin_dlat = math.sin(dlat / 2.0)
    sin_dlng = math.sin(dlng / 2.0)
    a = sin_dlat * sin_dlat + (
        math.cos(math.radians(v_lat1)) * math.cos(math.radians(v_lat2)) * sin_dlng * sin_dlng
    )
    a = min(1.0, max(0.0, a))
    return EARTH_RADIUS_KM * 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def calculate_travel_minutes(
    distance_km: float,
    speed_kmph: float = DEFAULT_TRAVEL_SPEED_KMPH,
) -> int:
    """Compute ceil(distance_km / speed_kmph * 60) with validated inputs."""
    distance = _validate_finite_real(distance_km, name="distance_km", min_value=0.0)
    speed = _validate_finite_real(speed_kmph, name="speed_kmph", strictly_positive=True)
    if distance == 0.0:
        return 0
    return math.ceil(distance / speed * 60.0)


def calculate_dish_eta_minutes(
    prep_minutes: int,
    restaurant_lat: float,
    restaurant_lng: float,
    user_lat: float,
    user_lng: float,
    *,
    speed_kmph: float = DEFAULT_TRAVEL_SPEED_KMPH,
) -> int:
    """Return dish preparation time plus simulated distance-based travel minutes."""
    prep = _validate_prep_minutes(prep_minutes)
    distance = haversine_distance_km(restaurant_lat, restaurant_lng, user_lat, user_lng)
    return prep + calculate_travel_minutes(distance, speed_kmph=speed_kmph)


def calculate_cart_eta_minutes(
    item_prep_minutes: Sequence[int],
    restaurant_lat: float,
    restaurant_lng: float,
    user_lat: float,
    user_lng: float,
    *,
    speed_kmph: float = DEFAULT_TRAVEL_SPEED_KMPH,
) -> int:
    """Return max item preparation time (parallel prep) plus travel minutes."""
    if not item_prep_minutes:
        raise ValueError("item_prep_minutes must contain at least one item.")
    preps = [_validate_prep_minutes(prep) for prep in item_prep_minutes]
    distance = haversine_distance_km(restaurant_lat, restaurant_lng, user_lat, user_lng)
    return max(preps) + calculate_travel_minutes(distance, speed_kmph=speed_kmph)
