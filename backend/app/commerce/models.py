"""Catalogue, persistent single-restaurant cart, confirmation, and order ORM models."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

VALID_VEG_TYPES: tuple[str, ...] = ("veg", "egg", "nonveg")
ORDER_STATUSES: tuple[str, ...] = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "CANCELLED",
)
ACKNOWLEDGEMENT_KEYS: tuple[str, ...] = ("budget_exceeded", "high_value")


class Restaurant(Base):
    """Restaurant catalogue record keyed by its original dataset string ID."""

    __tablename__ = "restaurants"
    __table_args__ = (
        CheckConstraint("btrim(id) <> ''", name="ck_restaurants_id_non_empty"),
        CheckConstraint("lat >= -90 AND lat <= 90", name="ck_restaurants_lat_range"),
        CheckConstraint("lng >= -180 AND lng <= 180", name="ck_restaurants_lng_range"),
        CheckConstraint("rating >= 0 AND rating <= 5", name="ck_restaurants_rating_range"),
        CheckConstraint("price_band >= 1 AND price_band <= 4", name="ck_restaurants_price_band"),
        Index("ix_restaurants_city_cuisine", "city", "cuisine"),
        Index("ix_restaurants_cuisine", "cuisine"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    city: Mapped[str] = mapped_column(Text, nullable=False)
    cuisine: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    lat: Mapped[float] = mapped_column(Double, nullable=False)
    lng: Mapped[float] = mapped_column(Double, nullable=False)
    rating: Mapped[Decimal] = mapped_column(Numeric(asdecimal=True), nullable=False)
    open_hours: Mapped[str] = mapped_column(Text, nullable=False)
    is_open: Mapped[bool] = mapped_column(Boolean, nullable=False)
    price_band: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    dishes: Mapped[list[Dish]] = relationship(back_populates="restaurant")


class Dish(Base):
    """Dish catalogue record keyed by its original dataset string ID.

    Dish names intentionally have no uniqueness constraint because the supplied
    catalogue repeats dish names under distinct dish IDs within restaurants.
    """

    __tablename__ = "dishes"
    __table_args__ = (
        CheckConstraint("btrim(id) <> ''", name="ck_dishes_id_non_empty"),
        CheckConstraint("veg_type IN ('veg', 'egg', 'nonveg')", name="ck_dishes_veg_type"),
        CheckConstraint("spice_level >= 0 AND spice_level <= 5", name="ck_dishes_spice_level"),
        CheckConstraint(
            "array_position(allergens, NULL) IS NULL",
            name="ck_dishes_allergens_no_nulls",
        ),
        CheckConstraint("price_paise > 0", name="ck_dishes_price_paise_positive"),
        CheckConstraint("prep_minutes >= 0", name="ck_dishes_prep_minutes_non_negative"),
        CheckConstraint("rating >= 0 AND rating <= 5", name="ck_dishes_rating_range"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "restaurants.id",
            name="fk_dishes_restaurant_id_restaurants",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    veg_type: Mapped[str] = mapped_column(Text, nullable=False)
    jain_friendly: Mapped[bool] = mapped_column(Boolean, nullable=False)
    spice_level: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    price_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    prep_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    rating: Mapped[Decimal] = mapped_column(Numeric(asdecimal=True), nullable=False)

    restaurant: Mapped[Restaurant] = relationship(back_populates="dishes")


class Cart(Base):
    """Single active cart owned by one authenticated user."""

    __tablename__ = "carts"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_carts_user_id"),
        CheckConstraint("version >= 1", name="ck_carts_version_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", name="fk_carts_user_id_users", ondelete="CASCADE"),
        nullable=False,
    )
    restaurant_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "restaurants.id",
            name="fk_carts_restaurant_id_restaurants",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    items: Mapped[list[CartItem]] = relationship(
        back_populates="cart",
        cascade="all, delete-orphan",
    )
    restaurant: Mapped[Restaurant | None] = relationship()


class CartItem(Base):
    """Line item belonging to a user's single-restaurant cart."""

    __tablename__ = "cart_items"
    __table_args__ = (
        UniqueConstraint("cart_id", "dish_id", name="uq_cart_items_cart_id_dish_id"),
        CheckConstraint(
            "quantity >= 1 AND quantity <= 100", name="ck_cart_items_quantity_positive"
        ),
        CheckConstraint("unit_price_paise > 0", name="ck_cart_items_unit_price_paise_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    cart_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("carts.id", name="fk_cart_items_cart_id_carts", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    dish_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey("dishes.id", name="fk_cart_items_dish_id_dishes", ondelete="RESTRICT"),
        nullable=False,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    cart: Mapped[Cart] = relationship(back_populates="items")
    dish: Mapped[Dish] = relationship()


class Confirmation(Base):
    """Version-bound, expiring checkout confirmation snapshot issued by preview_order."""

    __tablename__ = "confirmations"
    __table_args__ = (
        CheckConstraint("cart_version >= 1", name="ck_confirmations_cart_version_positive"),
        CheckConstraint("profile_version >= 1", name="ck_confirmations_profile_version_positive"),
        CheckConstraint("subtotal_paise > 0", name="ck_confirmations_subtotal_paise_positive"),
        CheckConstraint("eta_minutes >= 0", name="ck_confirmations_eta_minutes_non_negative"),
        CheckConstraint(
            "required_acknowledgements <@ ARRAY['budget_exceeded', 'high_value']::text[]",
            name="ck_confirmations_required_acks_valid",
        ),
        CheckConstraint(
            "array_position(required_acknowledgements, NULL) IS NULL",
            name="ck_confirmations_required_acks_no_nulls",
        ),
        CheckConstraint(
            "acknowledged_flags <@ ARRAY['budget_exceeded', 'high_value']::text[]",
            name="ck_confirmations_ack_flags_valid",
        ),
        CheckConstraint(
            "array_position(acknowledged_flags, NULL) IS NULL",
            name="ck_confirmations_ack_flags_no_nulls",
        ),
        CheckConstraint("expires_at > created_at", name="ck_confirmations_expires_after_created"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", name="fk_confirmations_user_id_users", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    cart_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("carts.id", name="fk_confirmations_cart_id_carts", ondelete="CASCADE"),
        nullable=False,
    )
    cart_version: Mapped[int] = mapped_column(Integer, nullable=False)
    profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    restaurant_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "restaurants.id",
            name="fk_confirmations_restaurant_id_restaurants",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    items_snapshot: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    subtotal_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    eta_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    required_acknowledgements: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    acknowledged_flags: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        default=list,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Order(Base):
    """Persisted order created atomically from a single valid confirmation."""

    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("confirmation_id", name="uq_orders_confirmation_id"),
        CheckConstraint("subtotal_paise > 0", name="ck_orders_subtotal_paise_positive"),
        CheckConstraint("total_paise = subtotal_paise", name="ck_orders_total_equals_subtotal"),
        CheckConstraint(
            "status IN ("
            "'PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED'"
            ")",
            name="ck_orders_status",
        ),
        CheckConstraint("eta_minutes >= 0", name="ck_orders_eta_minutes_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", name="fk_orders_user_id_users", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    restaurant_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "restaurants.id",
            name="fk_orders_restaurant_id_restaurants",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    confirmation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "confirmations.id",
            name="fk_orders_confirmation_id_confirmations",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    items_snapshot: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    subtotal_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    total_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="PLACED",
        server_default="PLACED",
    )
    placed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    eta_minutes: Mapped[int] = mapped_column(Integer, nullable=False)


class OrderEvent(Base):
    """Append-only audit record for every order status transition.

    Application services must never update or delete rows from this table.
    """

    __tablename__ = "order_events"
    __table_args__ = (
        CheckConstraint(
            "old_status IS NULL OR old_status IN ("
            "'PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED'"
            ")",
            name="ck_order_events_old_status",
        ),
        CheckConstraint(
            "new_status IN ("
            "'PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED'"
            ")",
            name="ck_order_events_new_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("orders.id", name="fk_order_events_order_id_orders", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    old_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_status: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
