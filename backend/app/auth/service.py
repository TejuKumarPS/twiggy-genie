"""Framework-agnostic identity provisioning, token hashing, and bearer authentication."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import statistics
import uuid
from datetime import UTC, datetime, timedelta

from pwdlib import PasswordHash
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import Profile, Session, User
from app.auth.schemas import AuthenticatedUser, DietType, ProfileResponse, UserAccountResponse
from app.commerce.models import Restaurant
from app.config import MAX_BUDGET_INR

AUTH_ERROR_MESSAGE = "Invalid or missing authentication credentials."
INVALID_CREDENTIALS_MESSAGE = "Invalid email or password."
_password_hasher = PasswordHash.recommended()
_DUMMY_PASSWORD_HASH: str | None = None


class AuthenticationError(Exception):
    """Raised on missing, malformed, unknown, expired, or revoked bearer credentials."""


class UnsupportedCityError(ValueError):
    """Raised when the requested city does not exist in the seeded restaurant catalogue."""


class EmailAlreadyRegisteredError(Exception):
    """Raised when attempting to register an email address that already exists."""


class InvalidCredentialsError(Exception):
    """Raised on unknown email, eval-only account without password, or wrong password."""


def hash_password(password: str) -> str:
    """Hash a plaintext password using pwdlib's recommended Argon2 defaults."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2 hash."""
    try:
        return bool(_password_hasher.verify(password, password_hash))
    except Exception:
        return False


def _get_dummy_password_hash() -> str:
    global _DUMMY_PASSWORD_HASH
    if _DUMMY_PASSWORD_HASH is None:
        _DUMMY_PASSWORD_HASH = hash_password("twiggy-dummy-password-for-timing")
    return _DUMMY_PASSWORD_HASH


def _paise_to_inr(paise: int) -> int | float:
    rupees, rem = divmod(paise, 100)
    return rupees if rem == 0 else round(paise / 100, 2)


def _to_profile_response(profile: Profile) -> ProfileResponse:
    return ProfileResponse(
        diet=profile.diet,
        allergens=list(profile.allergens),
        city=profile.city,
        address=profile.address,
        lat=profile.lat,
        lng=profile.lng,
        budget=_paise_to_inr(profile.budget_paise),
        version=profile.version,
    )


def _to_user_account_response(user: User, profile: Profile) -> UserAccountResponse:
    return UserAccountResponse(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        is_eval=user.is_eval,
        profile=_to_profile_response(profile),
    )


def hash_token(raw_token: str) -> str:
    """Return the lowercase SHA-256 hex digest for an opaque bearer token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_session_token() -> tuple[str, str]:
    """Generate a CSPRNG opaque bearer token and its SHA-256 digest."""
    raw_token = secrets.token_urlsafe(32)
    return raw_token, hash_token(raw_token)


def parse_bearer_token(authorization_header: str | None) -> str:
    """Extract the raw bearer token from an Authorization header without echoing it."""
    if not authorization_header:
        raise AuthenticationError(AUTH_ERROR_MESSAGE)

    parts = authorization_header.strip().split()
    if len(parts) != 2 or parts[0].casefold() != "bearer" or not parts[1]:
        raise AuthenticationError(AUTH_ERROR_MESSAGE)
    return parts[1]


async def resolve_city_profile_location(
    session: AsyncSession,
    requested_city: str,
) -> tuple[str, float, float, str]:
    """Resolve canonical city spelling and median restaurant coordinates from catalogue data."""
    rows = (
        await session.execute(
            select(Restaurant.city, Restaurant.lat, Restaurant.lng).where(
                func.lower(Restaurant.city) == requested_city.casefold()
            )
        )
    ).all()
    if not rows:
        raise UnsupportedCityError(f"Unsupported city '{requested_city}'.")

    canonical_city = str(rows[0].city)
    median_lat = float(statistics.median(float(row.lat) for row in rows))
    median_lng = float(statistics.median(float(row.lng) for row in rows))
    address = f"Simulated evaluation address, {canonical_city}"
    return canonical_city, median_lat, median_lng, address


async def create_eval_identity(
    session: AsyncSession,
    *,
    diet: DietType,
    allergens: list[str],
    city: str,
    budget_inr: int,
    ttl_seconds: int = 86400,
    now: datetime | None = None,
) -> tuple[AuthenticatedUser, str]:
    """Atomically create a fresh eval user, profile, and hashed session.

    Caller must pass a fresh AsyncSession without an already-open transaction so
    all writes succeed or roll back together.
    """
    if budget_inr < 0 or budget_inr > MAX_BUDGET_INR:
        raise ValueError(f"budget_inr must be between 0 and {MAX_BUDGET_INR}.")
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive.")

    issued_at = now if now is not None else datetime.now(UTC)
    if issued_at.tzinfo is None:
        issued_at = issued_at.replace(tzinfo=UTC)
    expires_at = issued_at + timedelta(seconds=ttl_seconds)

    raw_token, token_digest = generate_session_token()
    budget_paise = budget_inr * 100

    async with session.begin():
        canonical_city, lat, lng, address = await resolve_city_profile_location(session, city)

        user = User(id=uuid.uuid4(), is_eval=True, created_at=issued_at)
        session.add(user)
        # Explicit flush required because session factory sets autoflush=False.
        await session.flush()

        profile = Profile(
            user_id=user.id,
            diet=diet,
            allergens=list(allergens),
            city=canonical_city,
            address=address,
            lat=lat,
            lng=lng,
            budget_paise=budget_paise,
            version=1,
        )
        db_session = Session(
            id=uuid.uuid4(),
            user_id=user.id,
            token_hash=token_digest,
            expires_at=expires_at,
            revoked_at=None,
            created_at=issued_at,
        )
        session.add(profile)
        session.add(db_session)
        await session.flush()

        authenticated = AuthenticatedUser(
            user_id=user.id,
            session_id=db_session.id,
            is_eval=user.is_eval,
            diet=diet,
            allergens=list(profile.allergens),
            city=profile.city,
            address=profile.address,
            lat=profile.lat,
            lng=profile.lng,
            budget_paise=profile.budget_paise,
            profile_version=profile.version,
        )

    return authenticated, raw_token


async def authenticate_token(
    session: AsyncSession,
    raw_token: str,
    *,
    now: datetime | None = None,
) -> AuthenticatedUser:
    """Validate an opaque bearer token against hashed, unexpired, unrevoked session state."""
    if not raw_token or any(ch.isspace() for ch in raw_token):
        raise AuthenticationError(AUTH_ERROR_MESSAGE)

    current_time = now if now is not None else datetime.now(UTC)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=UTC)

    digest = hash_token(raw_token)
    row = (
        await session.execute(
            select(Session, User, Profile)
            .join(User, User.id == Session.user_id)
            .join(Profile, Profile.user_id == User.id)
            .where(Session.token_hash == digest)
        )
    ).one_or_none()
    if row is None:
        raise AuthenticationError(AUTH_ERROR_MESSAGE)

    db_session, user, profile = row
    if not hmac.compare_digest(db_session.token_hash, digest):
        raise AuthenticationError(AUTH_ERROR_MESSAGE)
    if db_session.revoked_at is not None:
        raise AuthenticationError(AUTH_ERROR_MESSAGE)
    if db_session.expires_at <= current_time:
        raise AuthenticationError(AUTH_ERROR_MESSAGE)

    return AuthenticatedUser(
        user_id=user.id,
        session_id=db_session.id,
        is_eval=user.is_eval,
        diet=profile.diet,
        allergens=list(profile.allergens),
        city=profile.city,
        address=profile.address,
        lat=profile.lat,
        lng=profile.lng,
        budget_paise=profile.budget_paise,
        profile_version=profile.version,
    )


async def authenticate_authorization_header(
    session: AsyncSession,
    authorization_header: str | None,
    *,
    now: datetime | None = None,
) -> AuthenticatedUser:
    """Parse Authorization: Bearer <token> and validate against persisted sessions."""
    raw_token = parse_bearer_token(authorization_header)
    return await authenticate_token(session, raw_token, now=now)


async def signup_user(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    display_name: str | None,
    diet: DietType,
    allergens: list[str],
    city: str,
    budget_inr: int,
    ttl_seconds: int = 86400,
    now: datetime | None = None,
) -> tuple[UserAccountResponse, str]:
    """Atomically register a user account, profile, and hashed bearer session."""
    if budget_inr <= 0 or budget_inr > MAX_BUDGET_INR:
        raise ValueError(f"budget_inr must be between 1 and {MAX_BUDGET_INR}.")
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive.")

    normalized_email = email.strip().lower()
    issued_at = now if now is not None else datetime.now(UTC)
    if issued_at.tzinfo is None:
        issued_at = issued_at.replace(tzinfo=UTC)
    expires_at = issued_at + timedelta(seconds=ttl_seconds)

    raw_token, token_digest = generate_session_token()
    password_digest = hash_password(password)
    budget_paise = budget_inr * 100

    try:
        async with session.begin():
            existing = (
                await session.execute(select(User.id).where(User.email == normalized_email))
            ).scalar_one_or_none()
            if existing is not None:
                raise EmailAlreadyRegisteredError("Email is already registered.")

            canonical_city, lat, lng, _ = await resolve_city_profile_location(session, city)
            address = f"Default delivery address, {canonical_city}"

            user = User(
                id=uuid.uuid4(),
                is_eval=False,
                email=normalized_email,
                display_name=display_name,
                password_hash=password_digest,
                created_at=issued_at,
            )
            session.add(user)
            await session.flush()

            profile = Profile(
                user_id=user.id,
                diet=diet,
                allergens=list(allergens),
                city=canonical_city,
                address=address,
                lat=lat,
                lng=lng,
                budget_paise=budget_paise,
                version=1,
            )
            db_session = Session(
                id=uuid.uuid4(),
                user_id=user.id,
                token_hash=token_digest,
                expires_at=expires_at,
                revoked_at=None,
                created_at=issued_at,
            )
            session.add(profile)
            session.add(db_session)
            await session.flush()

            account = _to_user_account_response(user, profile)
    except IntegrityError as exc:
        if "ix_users_email_unique" in str(exc.orig):
            raise EmailAlreadyRegisteredError("Email is already registered.") from None
        raise

    return account, raw_token


async def login_user(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    ttl_seconds: int = 86400,
    now: datetime | None = None,
) -> tuple[UserAccountResponse, str]:
    """Authenticate email + password and issue a fresh opaque bearer session."""
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive.")

    normalized_email = email.strip().lower()
    issued_at = now if now is not None else datetime.now(UTC)
    if issued_at.tzinfo is None:
        issued_at = issued_at.replace(tzinfo=UTC)
    expires_at = issued_at + timedelta(seconds=ttl_seconds)

    raw_token, token_digest = generate_session_token()

    async with session.begin():
        row = (
            await session.execute(
                select(User, Profile)
                .join(Profile, Profile.user_id == User.id)
                .where(User.email == normalized_email)
            )
        ).one_or_none()
        if row is None:
            verify_password(password, _get_dummy_password_hash())
            raise InvalidCredentialsError(INVALID_CREDENTIALS_MESSAGE)

        user, profile = row
        if not user.password_hash:
            verify_password(password, _get_dummy_password_hash())
            raise InvalidCredentialsError(INVALID_CREDENTIALS_MESSAGE)
        if not verify_password(password, user.password_hash):
            raise InvalidCredentialsError(INVALID_CREDENTIALS_MESSAGE)

        db_session = Session(
            id=uuid.uuid4(),
            user_id=user.id,
            token_hash=token_digest,
            expires_at=expires_at,
            revoked_at=None,
            created_at=issued_at,
        )
        session.add(db_session)
        await session.flush()

        account = _to_user_account_response(user, profile)

    return account, raw_token


async def logout_session(
    session: AsyncSession,
    *,
    raw_token: str,
    now: datetime | None = None,
) -> None:
    """Revoke the session identified by the bearer token's SHA-256 digest."""
    revoked_at = now if now is not None else datetime.now(UTC)
    if revoked_at.tzinfo is None:
        revoked_at = revoked_at.replace(tzinfo=UTC)
    digest = hash_token(raw_token)
    async with session.begin():
        await session.execute(
            update(Session)
            .where(Session.token_hash == digest, Session.revoked_at.is_(None))
            .values(revoked_at=revoked_at)
        )


async def get_user_account(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
) -> UserAccountResponse:
    """Return the sanitized user account and current profile."""
    row = (
        await session.execute(
            select(User, Profile)
            .join(Profile, Profile.user_id == User.id)
            .where(User.id == user_id)
        )
    ).one_or_none()
    if row is None:
        raise AuthenticationError(AUTH_ERROR_MESSAGE)
    user, profile = row
    return _to_user_account_response(user, profile)


async def update_user_profile(
    session: AsyncSession,
    *,
    user: AuthenticatedUser,
    diet: DietType | None = None,
    allergens: list[str] | None = None,
    city: str | None = None,
    budget_inr: int | None = None,
) -> ProfileResponse:
    """Update profile preferences atomically, bumping version on any actual change."""
    if budget_inr is not None and (budget_inr <= 0 or budget_inr > MAX_BUDGET_INR):
        raise ValueError(f"budget_inr must be between 1 and {MAX_BUDGET_INR}.")

    async with session.begin():
        profile = (
            await session.execute(
                select(Profile).where(Profile.user_id == user.user_id).with_for_update()
            )
        ).scalar_one_or_none()
        if profile is None:
            raise AuthenticationError(AUTH_ERROR_MESSAGE)

        changed = False
        if diet is not None and diet != profile.diet:
            profile.diet = diet
            changed = True
        if allergens is not None and list(allergens) != list(profile.allergens):
            profile.allergens = list(allergens)
            changed = True
        if city is not None:
            canonical_city, lat, lng, _ = await resolve_city_profile_location(session, city)
            if canonical_city != profile.city:
                profile.city = canonical_city
                profile.lat = lat
                profile.lng = lng
                profile.address = (
                    f"Simulated evaluation address, {canonical_city}"
                    if user.is_eval
                    else f"Default delivery address, {canonical_city}"
                )
                changed = True
        if budget_inr is not None:
            new_budget_paise = budget_inr * 100
            if new_budget_paise != profile.budget_paise:
                profile.budget_paise = new_budget_paise
                changed = True

        if changed:
            profile.version += 1
            await session.flush()

        return _to_profile_response(profile)
