"""import_row: one staging row of a batch, with raw and cleaned payloads."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import ImportBase
from app.db.enums import RowAction, enum_column

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.db.models.import_batch import ImportBatch
    from app.db.models.import_issue import ImportIssue


class ImportRow(ImportBase):
    """A single spreadsheet row, kept before and after field mapping."""

    __tablename__ = "import_row"

    batch_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("import_batch.id", name="fk_import_row_batch_id", ondelete="RESTRICT"),
        nullable=False,
    )
    row_no: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    cleaned_payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    row_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[RowAction | None] = mapped_column(
        enum_column(RowAction, name="import_row_action"), nullable=True
    )
    target_table: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True), nullable=True)

    batch: Mapped["ImportBatch"] = relationship(back_populates="rows")
    issues: Mapped[list["ImportIssue"]] = relationship(
        back_populates="row",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ImportIssue.severity",
    )

    __table_args__ = (
        Index("ix_import_row_batch_row_no", "batch_id", "row_no", unique=True),
        Index("ix_import_row_target", "target_table", "target_id"),
        Index("ix_import_row_row_hash", "row_hash"),
        CheckConstraint("row_no >= 1", name="ck_import_row_row_no_positive"),
        CheckConstraint(
            "char_length(row_hash) = 64", name="ck_import_row_row_hash_len"
        ),
        CheckConstraint(
            "row_hash ~ '^[0-9a-f]{64}$'", name="ck_import_row_row_hash_hex"
        ),
        CheckConstraint(
            "action <> 'error'::import_row_action OR target_table IS NULL",
            name="ck_import_row_error_has_no_target",
        ),
        CheckConstraint(
            "action <> 'unchanged'::import_row_action OR target_id IS NULL",
            name="ck_import_row_unchanged_has_no_target",
        ),
    )

    @property
    def has_error(self) -> bool:
        return self.action is RowAction.error

    def mark_action(
        self,
        action: RowAction,
        *,
        target_table: str | None = None,
        target_id: uuid.UUID | None = None,
    ) -> None:
        """Record the planned write for this row (called by the dry-run mapper)."""
        if action is RowAction.error and target_table is not None:
            raise ValueError("an error row cannot address a business table")
        self.action = action
        self.target_table = target_table
        self.target_id = target_id
