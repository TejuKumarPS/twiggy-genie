"""Alembic async migration environment backed by app.config.Settings."""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection

from app.auth import models as _auth_models  # noqa: F401
from app.commerce import models as _commerce_models  # noqa: F401
from app.config import get_settings
from app.db import Base, create_db_engine, dispose_engine, run_async

# Alembic Config object providing access to values in alembic.ini.
config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Shared metadata for future ORM models and autogenerate support.
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode without opening a database connection."""
    url = get_settings().get_database_url()
    context.configure(
        url=url.render_as_string(hide_password=True),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Execute migration steps inside the active transaction."""
    context.configure(connection=connection, target_metadata=target_metadata)

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Connect using SQLAlchemy URL directly to avoid ConfigParser interpolation bugs."""
    database_url = get_settings().get_database_url()
    connectable = create_db_engine(database_url, poolclass=pool.NullPool)
    try:
        async with connectable.connect() as connection:
            await connection.run_sync(do_run_migrations)
    finally:
        await dispose_engine(connectable)


def run_migrations_online() -> None:
    """Run migrations in 'online' mode using the Windows-compatible event loop helper."""
    run_async(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
