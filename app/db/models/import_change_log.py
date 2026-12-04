"""import_change_log: append-only record of writes to business tables.

Rollback reads this table in descending `seq` order and replays the stored
`before_snapshot`, which is why (target_table, target_id) and (batch_id, seq)
are indexed and why `seq` is unique inside a batch.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import ImportBase
from app.db.enums import ChangeOp, enum_column

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.db.models.import_batch import ImportBatch


class ImportChangeLog(ImportBase):
    """One business-table write performed while committing a batch."""

    __tablename__ = "import_change_log"

    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey(
            "import_batch.id",
            name="fk_import_change_log_batch_id",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    target_table: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    op: Mapped[ChangeOp] = mapped_column(
        enum_column(ChangeOp, name="import_change_op"), nullable=False
    )
    before_snapshot: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    after_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, nullable=False)

    batch: Mapped["ImportBatch | None"] = relationship(back_populates="change_logs")

    __table_args__ = (
        Index("ix_import_change_log_target", "target_table", "target_id"),
        Index("ix_import_change_log_batch_seq", "batch_id", "seq", unique=True),
        CheckConstraint("seq >= 1", name="ck_import_change_log_seq_positive"),
        CheckConstraint(
            "op <> 'insert'::import_change_op OR before_snapshot IS NULL",
            name="ck_import_change_log_insert_has_no_before",
        ),
        CheckConstraint(
            "op <> 'update'::import_change_op OR before_snapshot IS NOT NULL",
            name="ck_import_change_log_update_has_before",
        ),
    )

    def rollback_payload(self) -> dict | None:
        """Snapshot to write back when undoing this entry (None means delete)."""
        return self.before_snapshot
