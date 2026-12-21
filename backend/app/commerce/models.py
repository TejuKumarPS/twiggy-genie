"""Catalogue ORM models preserving original dataset identifiers and constraints."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Double,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

VALID_VEG_TYPES: tuple[str, ...] = ("veg", "egg", "nonveg")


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
