"""Unit tests for account password hashing and Pydantic account/profile schemas."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.auth.schemas import LoginRequest, ProfileUpdateRequest, SignupRequest
from app.auth.service import hash_password, verify_password


def test_argon2_password_hash_verify_roundtrip() -> None:
    plain = "StrongPass!2026"
    digest = hash_password(plain)
    assert digest != plain
    assert digest.startswith("$argon2")
    assert verify_password(plain, digest) is True
    assert verify_password("WrongPass!2026", digest) is False
    assert verify_password(plain, "not-a-valid-hash") is False


def test_signup_request_normalizes_and_validates() -> None:
    req = SignupRequest(
        email="  Alice.Smith@Example.COM ",
        password="ValidPassword123",
        display_name="  Alice   Smith  ",
        diet="Veg",
        allergens=["Peanuts", "milk", "groundnut"],
        city="  bengaluru  ",
    )
    assert req.email == "alice.smith@example.com"
    assert req.display_name == "Alice Smith"
    assert req.diet == "veg"
    assert req.allergens == ["peanut", "dairy"]
    assert req.city == "bengaluru"
    assert req.budget == 500

    # Blank display_name normalizes to None
    req_blank = SignupRequest(
        email="bob@example.com",
        password="ValidPassword123",
        display_name="   ",
        diet="nonveg",
        city="Mumbai",
    )
    assert req_blank.display_name is None

    # Bad email rejected
    with pytest.raises(ValidationError):
        SignupRequest(email="not-an-email", password="ValidPassword123", diet="veg", city="Pune")

    # Short password rejected (< 8 chars)
    with pytest.raises(ValidationError):
        SignupRequest(email="a@b.com", password="short", diet="veg", city="Pune")

    # Non-positive budget rejected (signup requires budget > 0)
    with pytest.raises(ValidationError):
        SignupRequest(
            email="a@b.com",
            password="ValidPassword123",
            diet="veg",
            city="Pune",
            budget=0,
        )


def test_login_and_profile_update_validation() -> None:
    login_req = LoginRequest(email="  USER@Example.COM ", password="x")
    assert login_req.email == "user@example.com"

    upd = ProfileUpdateRequest(diet="Jain", budget=800)
    assert upd.diet == "jain"
    assert upd.allergens is None
    assert upd.city is None
    assert upd.budget == 800

    with pytest.raises(ValidationError):
        ProfileUpdateRequest(budget=0)

    with pytest.raises(ValidationError):
        ProfileUpdateRequest(diet="keto")
