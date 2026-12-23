"""Unit tests for deterministic order status simulator and cancellation rules (no Docker)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.commerce.models import ORDER_STATUSES, OrderEvent
from app.commerce.services import (
    CancellationTooLateError,
    OrderAlreadyTerminalError,
    OrderSimulatorConfig,
    compute_order_progression,
    evaluate_cancellation_status,
)
from app.config import Settings

BASE_TIME = datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC)


def test_order_event_table_metadata() -> None:
    table = OrderEvent.__table__
    assert table.name == "order_events"
    assert set(ORDER_STATUSES) == {
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
        "CANCELLED",
    }
    check_names = {c.name for c in table.constraints if c.name}
    assert "ck_order_events_old_status" in check_names
    assert "ck_order_events_new_status" in check_names
    index_names = {idx.name for idx in table.indexes}
    assert "ix_order_events_order_id" in index_names


def test_simulator_exact_fraction_boundaries_for_long_eta() -> None:
    # eta=60 min (3600s): 10%=360s, 25%=900s, 50%=1800s, 100%=3600s (all > floors).
    config = OrderSimulatorConfig()
    thresholds = config.stage_thresholds_seconds(60)
    assert thresholds == {
        "ACCEPTED": Decimal(360),
        "PREPARING": Decimal(900),
        "OUT_FOR_DELIVERY": Decimal(1800),
        "DELIVERED": Decimal(3600),
    }

    cases = [
        (0, "PLACED", "ACCEPTED", 6),
        (359.999999, "PLACED", "ACCEPTED", 1),
        (360, "ACCEPTED", "PREPARING", 9),
        (899.999999, "ACCEPTED", "PREPARING", 1),
        (900, "PREPARING", "OUT_FOR_DELIVERY", 15),
        (1799.999999, "PREPARING", "OUT_FOR_DELIVERY", 1),
        (1800, "OUT_FOR_DELIVERY", "DELIVERED", 30),
        (3599.999999, "OUT_FOR_DELIVERY", "DELIVERED", 1),
        (3600, "DELIVERED", None, None),
        (7200, "DELIVERED", None, None),
    ]
    for offset_sec, expected_status, expected_next, expected_mins in cases:
        now = BASE_TIME + timedelta(seconds=offset_sec)
        result = compute_order_progression("PLACED", BASE_TIME, 60, now, config=config)
        assert result.status == expected_status
        assert result.next_status == expected_next
        assert result.estimated_minutes_to_next == expected_mins


def test_simulator_uses_absolute_floors_for_short_and_zero_eta() -> None:
    # eta=1 min (60s): fractions are 6s, 15s, 30s, 60s -> floors 10s, 25s, 50s, 90s win.
    config = OrderSimulatorConfig()
    assert config.stage_thresholds_seconds(1) == {
        "ACCEPTED": Decimal(10),
        "PREPARING": Decimal(25),
        "OUT_FOR_DELIVERY": Decimal(50),
        "DELIVERED": Decimal(90),
    }
    assert config.stage_thresholds_seconds(0) == {
        "ACCEPTED": Decimal(10),
        "PREPARING": Decimal(25),
        "OUT_FOR_DELIVERY": Decimal(50),
        "DELIVERED": Decimal(90),
    }

    floor_cases = (
        (9, "PLACED"),
        (10, "ACCEPTED"),
        (24, "ACCEPTED"),
        (25, "PREPARING"),
        (49, "PREPARING"),
        (50, "OUT_FOR_DELIVERY"),
        (89, "OUT_FOR_DELIVERY"),
        (90, "DELIVERED"),
    )
    for seconds, expected_status in floor_cases:
        result = compute_order_progression(
            "PLACED",
            BASE_TIME,
            1,
            BASE_TIME + timedelta(seconds=seconds),
        )
        assert result.status == expected_status


def test_simulator_multi_stage_jump_emits_chronological_intermediate_transitions() -> None:
    result = compute_order_progression(
        "PLACED",
        BASE_TIME,
        40,
        BASE_TIME + timedelta(minutes=25),
    )
    # eta=40m (2400s): ACCEPTED=240s, PREPARING=600s, OUT_FOR_DELIVERY=1200s, DELIVERED=2400s.
    assert result.status == "OUT_FOR_DELIVERY"
    assert result.next_status == "DELIVERED"
    assert result.estimated_minutes_to_next == 15
    assert result.transitions == (
        ("PLACED", "ACCEPTED", BASE_TIME + timedelta(seconds=240)),
        ("ACCEPTED", "PREPARING", BASE_TIME + timedelta(seconds=600)),
        ("PREPARING", "OUT_FOR_DELIVERY", BASE_TIME + timedelta(seconds=1200)),
    )


def test_simulator_terminal_and_non_regression_invariants() -> None:
    for terminal in ("DELIVERED", "CANCELLED"):
        for delta in (timedelta(minutes=-10), timedelta(0), timedelta(hours=10)):
            result = compute_order_progression(terminal, BASE_TIME, 30, BASE_TIME + delta)
            assert result.status == terminal
            assert result.transitions == ()
            assert result.next_status is None
            assert result.estimated_minutes_to_next is None

    # Past clock or already-advanced order must never regress.
    ahead = compute_order_progression(
        "PREPARING",
        BASE_TIME,
        60,
        BASE_TIME - timedelta(minutes=5),
    )
    assert ahead.status == "PREPARING"
    assert ahead.transitions == ()
    assert ahead.next_status == "OUT_FOR_DELIVERY"
    assert ahead.estimated_minutes_to_next == 30


@pytest.mark.parametrize("status", ["PLACED", "ACCEPTED"])
def test_cancel_allowed_in_early_stages(status: str) -> None:
    evaluate_cancellation_status(status)


@pytest.mark.parametrize("status", ["PREPARING", "OUT_FOR_DELIVERY"])
def test_cancel_rejected_too_late(status: str) -> None:
    with pytest.raises(CancellationTooLateError) as exc_info:
        evaluate_cancellation_status(status)
    assert exc_info.value.code == "CANCELLATION_TOO_LATE"
    assert exc_info.value.http_status == 409


@pytest.mark.parametrize("status", ["DELIVERED", "CANCELLED"])
def test_cancel_rejected_when_terminal(status: str) -> None:
    with pytest.raises(OrderAlreadyTerminalError) as exc_info:
        evaluate_cancellation_status(status)
    assert exc_info.value.code == "ORDER_ALREADY_TERMINAL"
    assert exc_info.value.http_status == 409


def test_simulator_settings_reject_inverted_thresholds() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            order_stage_accepted_fraction=0.30,
            order_stage_preparing_fraction=0.25,
        )
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            order_stage_preparing_floor_seconds=60,
            order_stage_out_for_delivery_floor_seconds=50,
        )
    with pytest.raises(ValueError):
        OrderSimulatorConfig(accepted_fraction=0.5, preparing_fraction=0.5)
    with pytest.raises(ValueError):
        OrderSimulatorConfig(accepted_floor_seconds=-1)
    with pytest.raises(ValueError):
        compute_order_progression("BOGUS_STATE", BASE_TIME, 30, BASE_TIME)
