"""Declarative base and the seven columns every business table carries.

The unified column set is declared once in :class:`ImportBase` so that the four
import tables cannot drift apart: id / org_id / site_id / created_at /
created_by / updated_at / deleted_at. Soft delete is a state on the row
(`deleted_at`), never a physical DELETE from business code.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, func
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

UNIFIED_COLUMNS: tuple[str, ...] = (
    "id",
    "org_id",
    "site_id",
    "created_at",
    "created_by",
    "updated_at",
    "deleted_at",
)


def utcnow() -> datetime:
    """Timezone-aware UTC timestamp used for soft-delete marks."""
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    """Single metadata root shared by models and Alembic autogenerate."""

    @classmethod
    def table_columns(cls) -> tuple[str, ...]:
        """Column names in physical table order (used by tests and checks)."""
        return tuple(column.name for column in cls.__table__.columns)


class ImportBase(Base):
    """Abstract parent: UUID primary key, org scoping, audit trail, soft delete."""

    __abstract__ = True

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    org_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    def soft_delete(self, at: datetime | None = None) -> datetime:
        """Mark this row deleted. Repeated calls keep the first timestamp."""
        if self.deleted_at is None:
            self.deleted_at = at or utcnow()
        return self.deleted_at

    def restore(self) -> None:
        """Clear the soft-delete mark; the row becomes visible again."""
        self.deleted_at = None

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None

    @classmethod
    def not_deleted(cls):
        """SQL predicate selecting live rows: `<table>.deleted_at IS NULL`."""
        return cls.deleted_at.is_(None)
