"""import framework: batch, row, issue and change log tables

Creates the four staging tables of the historical-data import framework, the
five PostgreSQL enum types they use, and the three composite indexes required by
the specification. `downgrade()` restores an empty schema, including the enum
types, so that upgrade -> downgrade -> upgrade can run repeatedly on the same
database.

Revision ID: 0001
Revises:
Create Date: 2026-12-04
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IMPORT_SOURCE_TYPE = postgresql.ENUM(
    "member_roster",
    "contract_ledger",
    "lease_ledger",
    "event_record",
    "interaction_record",
    name="import_source_type",
    create_type=False,
)
IMPORT_BATCH_STATUS = postgresql.ENUM(
    "uploaded",
    "parsed",
    "dry_run_ready",
    "dry_run_failed",
    "committing",
    "committed",
    "partially_failed",
    "rolling_back",
    "rolled_back",
    "rollback_partial",
    "cancelled",
    name="import_batch_status",
    create_type=False,
)
IMPORT_ROW_ACTION = postgresql.ENUM(
    "create",
    "update",
    "unchanged",
    "error",
    name="import_row_action",
    create_type=False,
)
IMPORT_ISSUE_SEVERITY = postgresql.ENUM(
    "error",
    "warning",
    name="import_issue_severity",
    create_type=False,
)
IMPORT_CHANGE_OP = postgresql.ENUM(
    "insert",
    "update",
    name="import_change_op",
    create_type=False,
)

ENUM_TYPES = (
    IMPORT_SOURCE_TYPE,
    IMPORT_BATCH_STATUS,
    IMPORT_ROW_ACTION,
    IMPORT_ISSUE_SEVERITY,
    IMPORT_CHANGE_OP,
)

def upgrade() -> None:
    bind = op.get_bind()
    for enum_type in ENUM_TYPES:
        enum_type.create(bind, checkfirst=True)

    op.create_table(
        "import_batch",
        sa.Column("source_type", IMPORT_SOURCE_TYPE, nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("file_sha256", sa.String(length=64), nullable=False),
        sa.Column("sheet_name", sa.String(length=128), nullable=True),
        sa.Column("mapper_version", sa.String(length=32), nullable=False),
        sa.Column("mapping_override", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "status",
            IMPORT_BATCH_STATUS,
            server_default=sa.text("'uploaded'::import_batch_status"),
            nullable=False,
        ),
        sa.Column("total_rows", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("updated_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("unchanged_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("error_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("warning_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("dry_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rolled_back_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rollback_deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "file_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_import_batch_file_sha256_hex",
        ),
        sa.CheckConstraint(
            "char_length(file_sha256) = 64",
            name="ck_import_batch_file_sha256_len",
        ),
        sa.CheckConstraint(
            "total_rows >= 0 AND created_count >= 0 AND updated_count >= 0 "
            "AND unchanged_count >= 0 AND error_count >= 0 AND warning_count >= 0",
            name="ck_import_batch_counts_non_negative",
        ),
        sa.CheckConstraint(
            "error_count + warning_count <= total_rows",
            name="ck_import_batch_issue_counts_within_total",
        ),
        sa.CheckConstraint(
            "rollback_deadline IS NULL OR committed_at IS NULL "
            "OR rollback_deadline >= committed_at",
            name="ck_import_batch_rollback_deadline_after_commit",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_import_batch"),
    )
    op.create_index(
        "ix_import_batch_org_source_sha",
        "import_batch",
        ["org_id", "source_type", "file_sha256"],
        unique=False,
    )
    op.create_index(
        "ix_import_batch_source_sha",
        "import_batch",
        ["source_type", "file_sha256"],
        unique=False,
    )
    op.create_index("ix_import_batch_status", "import_batch", ["status"], unique=False)

    op.create_table(
        "import_row",
        sa.Column("batch_id", sa.UUID(), nullable=False),
        sa.Column("row_no", sa.Integer(), nullable=False),
        sa.Column("raw_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("cleaned_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("row_hash", sa.String(length=64), nullable=False),
        sa.Column("action", IMPORT_ROW_ACTION, nullable=True),
        sa.Column("target_table", sa.String(length=64), nullable=True),
        sa.Column("target_id", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("row_no >= 1", name="ck_import_row_row_no_positive"),
        sa.CheckConstraint("char_length(row_hash) = 64", name="ck_import_row_row_hash_len"),
        sa.CheckConstraint("row_hash ~ '^[0-9a-f]{64}$'", name="ck_import_row_row_hash_hex"),
        sa.CheckConstraint(
            "action <> 'error'::import_row_action OR target_table IS NULL",
            name="ck_import_row_error_has_no_target",
        ),
        sa.CheckConstraint(
            "action <> 'unchanged'::import_row_action OR target_id IS NULL",
            name="ck_import_row_unchanged_has_no_target",
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["import_batch.id"],
            name="fk_import_row_batch_id",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_import_row"),
    )
    op.create_index(
        "ix_import_row_batch_row_no",
        "import_row",
        ["batch_id", "row_no"],
        unique=True,
    )
    op.create_index("ix_import_row_row_hash", "import_row", ["row_hash"], unique=False)
    op.create_index(
        "ix_import_row_target",
        "import_row",
        ["target_table", "target_id"],
        unique=False,
    )

    op.create_table(
        "import_issue",
        sa.Column("row_id", sa.UUID(), nullable=False),
        sa.Column("field", sa.String(length=128), nullable=True),
        sa.Column("severity", IMPORT_ISSUE_SEVERITY, nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["row_id"],
            ["import_row.id"],
            name="fk_import_issue_row_id",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_import_issue"),
    )
    op.create_index("ix_import_issue_code", "import_issue", ["code"], unique=False)
    op.create_index(
        "ix_import_issue_row_severity",
        "import_issue",
        ["row_id", "severity"],
        unique=False,
    )

    op.create_table(
        "import_change_log",
        sa.Column("batch_id", sa.UUID(), nullable=True),
        sa.Column("target_table", sa.String(length=64), nullable=False),
        sa.Column("target_id", sa.UUID(), nullable=False),
        sa.Column("op", IMPORT_CHANGE_OP, nullable=False),
        sa.Column("before_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("seq >= 1", name="ck_import_change_log_seq_positive"),
        sa.CheckConstraint(
            "op <> 'insert'::import_change_op OR before_snapshot IS NULL",
            name="ck_import_change_log_insert_has_no_before",
        ),
        sa.CheckConstraint(
            "op <> 'update'::import_change_op OR before_snapshot IS NOT NULL",
            name="ck_import_change_log_update_has_before",
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["import_batch.id"],
            name="fk_import_change_log_batch_id",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_import_change_log"),
    )
    op.create_index(
        "ix_import_change_log_target",
        "import_change_log",
        ["target_table", "target_id"],
        unique=False,
    )
    op.create_index(
        "ix_import_change_log_batch_seq",
        "import_change_log",
        ["batch_id", "seq"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_import_change_log_batch_seq", table_name="import_change_log")
    op.drop_index("ix_import_change_log_target", table_name="import_change_log")
    op.drop_table("import_change_log")

    op.drop_index("ix_import_issue_row_severity", table_name="import_issue")
    op.drop_index("ix_import_issue_code", table_name="import_issue")
    op.drop_table("import_issue")

    op.drop_index("ix_import_row_target", table_name="import_row")
    op.drop_index("ix_import_row_row_hash", table_name="import_row")
    op.drop_index("ix_import_row_batch_row_no", table_name="import_row")
    op.drop_table("import_row")

    op.drop_index("ix_import_batch_status", table_name="import_batch")
    op.drop_index("ix_import_batch_source_sha", table_name="import_batch")
    op.drop_index("ix_import_batch_org_source_sha", table_name="import_batch")
    op.drop_table("import_batch")

    bind = op.get_bind()
    for enum_type in reversed(ENUM_TYPES):
        enum_type.drop(bind, checkfirst=True)
