"""SQLAlchemy 2.x models for users, profiles, and hashed opaque bearer sessions."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

VALID_DIETS: tuple[str, ...] = ("veg", "jain", "eggetarian", "nonveg")


class User(Base):
    """User identity record (evaluation or registered account)."""

    __tablename__ = "users"
    __table_args__ = (
        Index(
            "ix_users_email_unique",
            "email",
            unique=True,
            postgresql_where=text("email IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    is_eval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    email: Mapped[str | None] = mapped_column(Text, nullable=True)
    display_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    profile: Mapped[Profile | None] = relationship(back_populates="user", uselist=False)
    sessions: Mapped[list[Session]] = relationship(back_populates="user")


class Profile(Base):
    """User dietary, allergen, location, and default-budget preferences."""

    __tablename__ = "profiles"
    __table_args__ = (
        CheckConstraint(
            "diet IN ('veg', 'jain', 'eggetarian', 'nonveg')",
            name="ck_profiles_diet",
        ),
        CheckConstraint(
            "array_position(allergens, NULL) IS NULL",
            name="ck_profiles_allergens_no_nulls",
        ),
        CheckConstraint("btrim(city) <> ''", name="ck_profiles_city_non_empty"),
        CheckConstraint("btrim(address) <> ''", name="ck_profiles_address_non_empty"),
        CheckConstraint("lat >= -90 AND lat <= 90", name="ck_profiles_lat_range"),
        CheckConstraint("lng >= -180 AND lng <= 180", name="ck_profiles_lng_range"),
        CheckConstraint("budget_paise >= 0", name="ck_profiles_budget_paise_non_negative"),
        CheckConstraint("version >= 1", name="ck_profiles_version_positive"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", name="fk_profiles_user_id_users", ondelete="CASCADE"),
        primary_key=True,
    )
    diet: Mapped[str] = mapped_column(Text, nullable=False)
    allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    city: Mapped[str] = mapped_column(Text, nullable=False)
    address: Mapped[str] = mapped_column(Text, nullable=False)
    lat: Mapped[float] = mapped_column(Double, nullable=False)
    lng: Mapped[float] = mapped_column(Double, nullable=False)
    budget_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    user: Mapped[User] = relationship(back_populates="profile")


class Session(Base):
    """Server-side opaque session storing only SHA-256 digests of bearer tokens."""

    __tablename__ = "sessions"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_sessions_token_hash"),
        CheckConstraint("btrim(token_hash) <> ''", name="ck_sessions_token_hash_non_empty"),
        CheckConstraint("expires_at > created_at", name="ck_sessions_expires_after_created"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", name="fk_sessions_user_id_users", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    user: Mapped[User] = relationship(back_populates="sessions")
