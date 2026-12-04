"""import_batch: one uploaded file (or one sheet of it) and its lifecycle state."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import ImportBase, utcnow
from app.db.enums import BatchStatus, ImportSourceType, enum_column
from app.db.transitions import next_states, validate_transition

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.db.models.import_change_log import ImportChangeLog
    from app.db.models.import_row import ImportRow


class ImportBatch(ImportBase):
    """A batch of staging rows produced from one file upload."""

    __tablename__ = "import_batch"

    source_type: Mapped[ImportSourceType] = mapped_column(
        enum_column(ImportSourceType, name="import_source_type"), nullable=False
    )
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    sheet_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    mapper_version: Mapped[str] = mapped_column(String(32), nullable=False)
    mapping_override: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    status: Mapped[BatchStatus] = mapped_column(
        enum_column(BatchStatus, name="import_batch_status"),
        nullable=False,
        default=BatchStatus.uploaded,
        server_default=text("'uploaded'::import_batch_status"),
    )
    total_rows: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    created_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    updated_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    unchanged_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    error_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    warning_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    dry_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    committed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    rolled_back_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    rollback_deadline: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    rows: Mapped[list["ImportRow"]] = relationship(
        back_populates="batch",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ImportRow.row_no",
    )
    change_logs: Mapped[list["ImportChangeLog"]] = relationship(
        back_populates="batch",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ImportChangeLog.seq",
    )

    __table_args__ = (
        Index(
            "ix_import_batch_org_source_sha",
            "org_id",
            "source_type",
            "file_sha256",
        ),
        Index("ix_import_batch_status", "status"),
        Index("ix_import_batch_source_sha", "source_type", "file_sha256"),
        CheckConstraint(
            "char_length(file_sha256) = 64",
            name="ck_import_batch_file_sha256_len",
        ),
        CheckConstraint(
            "file_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_import_batch_file_sha256_hex",
        ),
        CheckConstraint(
            "total_rows >= 0 AND created_count >= 0 AND updated_count >= 0 "
            "AND unchanged_count >= 0 AND error_count >= 0 AND warning_count >= 0",
            name="ck_import_batch_counts_non_negative",
        ),
        CheckConstraint(
            "error_count + warning_count <= total_rows",
            name="ck_import_batch_issue_counts_within_total",
        ),
        CheckConstraint(
            "rollback_deadline IS NULL OR committed_at IS NULL "
            "OR rollback_deadline >= committed_at",
            name="ck_import_batch_rollback_deadline_after_commit",
        ),
    )

    @property
    def allowed_next_states(self) -> frozenset[BatchStatus]:
        return next_states(self.status)

    def can_transition_to(self, target: BatchStatus) -> bool:
        return target in next_states(self.status)

    def transition_to(
        self, target: BatchStatus, *, at: datetime | None = None
    ) -> BatchStatus:
        """Move the batch to `target`, stamping the matching timestamp.

        Raises InvalidTransition when the pair is not in the legal table; the
        status is left untouched in that case.
        """
        validate_transition(self.status, target)
        moment = at or utcnow()
        self.status = target
        if target is BatchStatus.dry_run_ready:
            self.dry_run_at = moment
        elif target is BatchStatus.committed:
            self.committed_at = moment
            if self.rollback_deadline is None:
                self.rollback_deadline = moment
        elif target is BatchStatus.rolled_back:
            self.rolled_back_at = moment
        return self.status
