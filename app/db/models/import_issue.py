"""import_issue: one row-level validation problem (error or warning)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import ImportBase
from app.db.enums import IssueSeverity, enum_column

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.db.models.import_row import ImportRow


class ImportIssue(ImportBase):
    """A single field-level problem attached to a staging row."""

    __tablename__ = "import_issue"

    row_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("import_row.id", name="fk_import_issue_row_id", ondelete="RESTRICT"),
        nullable=False,
    )
    field: Mapped[str | None] = mapped_column(String(128), nullable=True)
    severity: Mapped[IssueSeverity] = mapped_column(
        enum_column(IssueSeverity, name="import_issue_severity"), nullable=False
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)

    row: Mapped["ImportRow"] = relationship(back_populates="issues")

    __table_args__ = (
        Index("ix_import_issue_row_severity", "row_id", "severity"),
        Index("ix_import_issue_code", "code"),
    )

    @property
    def blocking(self) -> bool:
        return self.severity is IssueSeverity.error
