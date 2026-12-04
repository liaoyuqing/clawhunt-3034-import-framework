"""Engine/session factory.

The database URL never lives in the repository: it is read from the environment
variable IMPORT_DATABASE_URL at call time and the connection string is never
logged.
"""

from __future__ import annotations

import os
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

DATABASE_URL_ENV = "IMPORT_DATABASE_URL"


def database_url() -> str:
    """Return the configured URL or fail loudly with an actionable message."""
    url = os.environ.get(DATABASE_URL_ENV, "").strip()
    if not url:
        raise RuntimeError(
            f"{DATABASE_URL_ENV} is not set; export it before running against PostgreSQL"
        )
    return url


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    return create_engine(database_url(), pool_pre_ping=True, future=True)


@lru_cache(maxsize=1)
def get_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False, future=True)
