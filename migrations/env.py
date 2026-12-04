"""Alembic environment.

The database URL comes from IMPORT_DATABASE_URL only; nothing is hard-coded and
the URL is never echoed into logs, so migration transcripts are safe to paste.
"""

from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.db.base import Base
from app.db.models import (  # noqa: F401  (import registers the four tables)
    ImportBatch,
    ImportChangeLog,
    ImportIssue,
    ImportRow,
)

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

DATABASE_URL_ENV = "IMPORT_DATABASE_URL"


def database_url() -> str:
    url = os.environ.get(DATABASE_URL_ENV, "").strip()
    if not url:
        raise RuntimeError(
            f"{DATABASE_URL_ENV} is not set; export a PostgreSQL 16 URL before "
            "running alembic"
        )
    return url


def configure_context(**kwargs) -> None:
    common = {
        "target_metadata": target_metadata,
        "compare_type": True,
        "compare_server_default": False,
        "include_schemas": False,
    }
    common.update(kwargs)
    context.configure(**common)


def run_migrations_offline() -> None:
    configure_context(
        url=database_url(),
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = database_url()
    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        future=True,
    )
    with connectable.connect() as connection:
        configure_context(connection=connection)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
