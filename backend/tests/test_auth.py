"""Unit tests for eval-token request validation, normalization, tokens, and auth parsing."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import ValidationError

from app.auth.models import VALID_DIETS, Profile, Session, User
from app.auth.schemas import EvalTokenRequest, normalize_allergens
from app.auth.service import (
    AuthenticationError,
    authenticate_token,
    create_eval_identity,
    generate_session_token,
    hash_token,
    parse_bearer_token,
)
from app.config import MAX_BUDGET_INR, Settings
from app.db import Base


def test_auth_tables_registered_on_metadata() -> None:
    assert {"users", "profiles", "sessions"} <= set(Base.metadata.tables.keys())
    assert VALID_DIETS == ("veg", "jain", "eggetarian", "nonveg")


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg", " VEG ", "Jain"])
def test_eval_token_request_supports_all_diets_and_normalizes_whitespace(diet: str) -> None:
    req = EvalTokenRequest(diet=diet, city="  bengaluru  ")
    assert req.diet == diet.strip().casefold()
    assert req.city == "bengaluru"
    assert req.budget == 500
    assert req.allergens == []


def test_allergen_normalization_aliases_dedup_and_preserves_unknown() -> None:
    normalized = normalize_allergens(
        [
            "Peanuts",
            "peanut",
            "Tree Nuts",
            "tree-nut",
            "EGGS",
            "soya",
            "Sesame",
            "  Mustard-Seeds  ",
            "sesame",
        ]
    )
    assert normalized == ["peanut", "tree_nut", "egg", "soy", "sesame", "mustard_seeds"]


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"diet": "vegan", "city": "Bengaluru"},
        {"diet": "veg", "city": "   "},
        {"diet": "veg", "city": 123},
        {"diet": "veg", "city": "Bengaluru", "budget": -1},
        {"diet": "veg", "city": "Bengaluru", "budget": MAX_BUDGET_INR + 1},
        {"diet": "veg", "city": "Bengaluru", "budget": True},
        {"diet": "veg", "city": "Bengaluru", "budget": 500.5},
        {"diet": "veg", "city": "Bengaluru", "budget": "500"},
        {"diet": "veg", "city": "Bengaluru", "budget": None},
        {"diet": "veg", "city": "Bengaluru", "allergens": "peanut"},
        {"diet": "veg", "city": "Bengaluru", "allergens": [""]},
        {"diet": "veg", "city": "Bengaluru", "allergens": [None]},
        {"diet": "veg", "city": "Bengaluru", "user_id": str(uuid.uuid4())},
        {"diet": "veg", "city": "Bengaluru", "is_eval": False},
        {"diet": "veg", "city": "Bengaluru", "token": "forged"},
    ],
)
def test_eval_token_request_rejects_invalid_and_privileged_fields(bad_payload: dict) -> None:
    with pytest.raises(ValidationError):
        EvalTokenRequest(**bad_payload)


def test_token_generation_and_deterministic_digest() -> None:
    raw_a, digest_a = generate_session_token()
    raw_b, digest_b = generate_session_token()

    assert raw_a != raw_b
    assert digest_a != digest_b
    assert len(raw_a) >= 40
    assert len(digest_a) == 64
    assert hash_token(raw_a) == digest_a
    assert raw_a not in digest_a


@pytest.mark.parametrize(
    "bad_header",
    [
        None,
        "",
        "   ",
        "Basic abcdef",
        "Bearer",
        "Bearer   ",
        "Bearer token1 token2",
        "Token abcdef",
    ],
)
def test_parse_bearer_token_rejects_invalid_headers(bad_header: str | None) -> None:
    with pytest.raises(AuthenticationError):
        parse_bearer_token(bad_header)


def test_parse_bearer_token_accepts_valid_header_case_insensitive_scheme() -> None:
    assert parse_bearer_token("Bearer tok_123") == "tok_123"
    assert parse_bearer_token("bearer   tok_456  ") == "tok_456"


async def test_authenticate_token_rejects_expired_and_revoked_sessions() -> None:
    now = datetime.now(UTC)
    raw_token, digest = generate_session_token()
    user = User(id=uuid.uuid4(), is_eval=True, created_at=now - timedelta(hours=2))
    profile = Profile(
        user_id=user.id,
        diet="veg",
        allergens=["peanut"],
        city="Bengaluru",
        address="Simulated evaluation address, Bengaluru",
        lat=12.97,
        lng=77.59,
        budget_paise=50000,
        version=1,
    )

    def _mock_session_returning(db_session: Session | None) -> AsyncMock:
        mock = AsyncMock()
        result = MagicMock()
        result.one_or_none.return_value = (
            None if db_session is None else (db_session, user, profile)
        )
        mock.execute.return_value = result
        return mock

    # Valid session succeeds
    valid_session = Session(
        id=uuid.uuid4(),
        user_id=user.id,
        token_hash=digest,
        created_at=now - timedelta(minutes=5),
        expires_at=now + timedelta(minutes=5),
        revoked_at=None,
    )
    authed = await authenticate_token(_mock_session_returning(valid_session), raw_token, now=now)
    assert authed.user_id == user.id
    assert authed.budget_paise == 50000
    assert authed.allergens == ["peanut"]

    # Expired session (exact boundary <= now) fails
    expired_session = Session(
        id=uuid.uuid4(),
        user_id=user.id,
        token_hash=digest,
        created_at=now - timedelta(hours=1),
        expires_at=now,
        revoked_at=None,
    )
    with pytest.raises(AuthenticationError):
        await authenticate_token(_mock_session_returning(expired_session), raw_token, now=now)

    # Revoked session fails
    revoked_session = Session(
        id=uuid.uuid4(),
        user_id=user.id,
        token_hash=digest,
        created_at=now - timedelta(minutes=5),
        expires_at=now + timedelta(minutes=5),
        revoked_at=now - timedelta(seconds=1),
    )
    with pytest.raises(AuthenticationError):
        await authenticate_token(_mock_session_returning(revoked_session), raw_token, now=now)

    # Unknown token fails
    with pytest.raises(AuthenticationError):
        await authenticate_token(_mock_session_returning(None), raw_token, now=now)

    # Whitespace in raw token fails without DB query
    empty_mock = _mock_session_returning(valid_session)
    with pytest.raises(AuthenticationError):
        await authenticate_token(empty_mock, "bad token", now=now)
    empty_mock.execute.assert_not_awaited()


async def test_budget_inr_integer_paise_boundaries() -> None:
    req = EvalTokenRequest(diet="veg", city="Bengaluru", budget=MAX_BUDGET_INR)
    assert req.budget == MAX_BUDGET_INR
    assert req.budget * 100 == 2_147_483_600

    settings_ok = Settings(_env_file=None, default_eval_budget_inr=MAX_BUDGET_INR)
    assert settings_ok.default_eval_budget_inr == MAX_BUDGET_INR

    with pytest.raises(ValidationError):
        Settings(_env_file=None, default_eval_budget_inr=MAX_BUDGET_INR + 1)

    unused_session = AsyncMock()
    with pytest.raises(ValueError, match=str(MAX_BUDGET_INR)):
        await create_eval_identity(
            unused_session,
            diet="veg",
            allergens=[],
            city="Bengaluru",
            budget_inr=MAX_BUDGET_INR + 1,
        )
    unused_session.begin.assert_not_called()
