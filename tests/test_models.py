"""Table shape: the four tables, their columns, indexes, foreign keys and enums."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import CheckConstraint, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID

from app.db.base import UNIFIED_COLUMNS, Base
from app.db.enums import BatchStatus, ChangeOp, ImportSourceType, IssueSeverity, RowAction
from app.db.models import IMPORT_TABLES, ImportBatch, ImportChangeLog, ImportIssue, ImportRow

MODELS = (ImportBatch, ImportRow, ImportIssue, ImportChangeLog)

BUSINESS_COLUMNS = {
    "import_batch": (
        "source_type",
        "file_name",
        "file_sha256",
        "sheet_name",
        "mapper_version",
        "mapping_override",
        "status",
        "total_rows",
        "created_count",
        "updated_count",
        "unchanged_count",
        "error_count",
        "warning_count",
        "dry_run_at",
        "committed_at",
        "rolled_back_at",
        "rollback_deadline",
    ),
    "import_row": (
        "batch_id",
        "row_no",
        "raw_payload",
        "cleaned_payload",
        "row_hash",
        "action",
        "target_table",
        "target_id",
    ),
    "import_issue": ("row_id", "field", "severity", "code", "message"),
    "import_change_log": (
        "batch_id",
        "target_table",
        "target_id",
        "op",
        "before_snapshot",
        "after_snapshot",
        "seq",
    ),
}


def test_four_tables_registered() -> None:
    assert set(Base.metadata.tables) == set(IMPORT_TABLES)
    assert len(IMPORT_TABLES) == 4
    assert len(Base.metadata.tables) == 4


@pytest.mark.parametrize("table_name", IMPORT_TABLES)
def test_unified_columns_on_every_table(table_name: str) -> None:
    columns = {column.name for column in Base.metadata.tables[table_name].columns}
    assert set(UNIFIED_COLUMNS) <= columns
    assert len(UNIFIED_COLUMNS) == 7


@pytest.mark.parametrize("table_name", IMPORT_TABLES)
def test_business_columns_match_the_specification(table_name: str) -> None:
    columns = {column.name for column in Base.metadata.tables[table_name].columns}
    assert columns == set(UNIFIED_COLUMNS) | set(BUSINESS_COLUMNS[table_name])


@pytest.mark.parametrize("model", MODELS)
def test_primary_key_is_single_uuid(model: type) -> None:
    table = model.__table__
    assert [column.name for column in table.primary_key.columns] == ["id"]
    assert isinstance(table.columns["id"].type, PgUUID)


@pytest.mark.parametrize(
    ("index_name", "table_name", "columns", "unique"),
    [
        (
            "ix_import_batch_org_source_sha",
            "import_batch",
            ("org_id", "source_type", "file_sha256"),
            False,
        ),
        ("ix_import_row_batch_row_no", "import_row", ("batch_id", "row_no"), True),
        ("ix_import_row_target", "import_row", ("target_table", "target_id"), False),
        (
            "ix_import_change_log_target",
            "import_change_log",
            ("target_table", "target_id"),
            False,
        ),
    ],
)
def test_required_index_exists(
    index_name: str, table_name: str, columns: tuple[str, ...], unique: bool
) -> None:
    indexes = {index.name: index for index in Base.metadata.tables[table_name].indexes}
    assert index_name in indexes
    index = indexes[index_name]
    assert tuple(column.name for column in index.columns) == columns
    assert index.unique is unique


@pytest.mark.parametrize(
    ("child_table", "column", "parent_table", "ondelete"),
    [
        ("import_row", "batch_id", "import_batch", "RESTRICT"),
        ("import_issue", "row_id", "import_row", "RESTRICT"),
        ("import_change_log", "batch_id", "import_batch", "RESTRICT"),
    ],
)
def test_foreign_keys_point_at_the_right_table(
    child_table: str, column: str, parent_table: str, ondelete: str
) -> None:
    table = Base.metadata.tables[child_table]
    foreign_keys = list(table.columns[column].foreign_keys)
    assert len(foreign_keys) == 1
    target = foreign_keys[0]
    assert target.column.table.name == parent_table
    assert target.column.name == "id"
    assert target.ondelete == ondelete


@pytest.mark.parametrize(
    ("enum_name", "enum_cls", "expected"),
    [
        (
            "import_source_type",
            ImportSourceType,
            (
                "member_roster",
                "contract_ledger",
                "lease_ledger",
                "event_record",
                "interaction_record",
            ),
        ),
        (
            "import_batch_status",
            BatchStatus,
            (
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
            ),
        ),
        ("import_row_action", RowAction, ("create", "update", "unchanged", "error")),
        ("import_issue_severity", IssueSeverity, ("error", "warning")),
        ("import_change_op", ChangeOp, ("insert", "update")),
    ],
)
def test_enum_values(enum_name: str, enum_cls: type, expected: tuple[str, ...]) -> None:
    assert tuple(member.value for member in enum_cls) == expected
    assert len(expected) == len(enum_cls)


def test_enum_types_are_native_postgres_names() -> None:
    sql_names = {}
    for table_name in IMPORT_TABLES:
        for column in Base.metadata.tables[table_name].columns:
            if getattr(column.type, "native_enum", False):
                sql_names[column.type.name] = tuple(column.type.enums)
    assert set(sql_names) == {
        "import_source_type",
        "import_batch_status",
        "import_row_action",
        "import_issue_severity",
        "import_change_op",
    }
    assert sql_names["import_batch_status"] == tuple(
        member.value for member in BatchStatus
    )


@pytest.mark.parametrize(
    ("table_name", "column"),
    [
        ("import_batch", "mapping_override"),
        ("import_row", "raw_payload"),
        ("import_row", "cleaned_payload"),
        ("import_change_log", "before_snapshot"),
        ("import_change_log", "after_snapshot"),
    ],
)
def test_payload_columns_are_jsonb(table_name: str, column: str) -> None:
    assert isinstance(Base.metadata.tables[table_name].columns[column].type, JSONB)


@pytest.mark.parametrize(
    ("table_name", "column", "nullable"),
    [
        ("import_batch", "org_id", False),
        ("import_batch", "site_id", True),
        ("import_batch", "created_at", False),
        ("import_batch", "created_by", True),
        ("import_batch", "updated_at", False),
        ("import_batch", "deleted_at", True),
        ("import_batch", "status", False),
        ("import_batch", "file_sha256", False),
        ("import_batch", "mapping_override", True),
        ("import_row", "batch_id", False),
        ("import_row", "row_no", False),
        ("import_row", "action", True),
        ("import_row", "target_id", True),
        ("import_issue", "row_id", False),
        ("import_issue", "field", True),
        ("import_issue", "severity", False),
        ("import_change_log", "target_id", False),
        ("import_change_log", "before_snapshot", True),
        ("import_change_log", "after_snapshot", False),
    ],
)
def test_nullability(table_name: str, column: str, nullable: bool) -> None:
    assert Base.metadata.tables[table_name].columns[column].nullable is nullable


CHECK_NAMES = {
    "import_batch": {
        "ck_import_batch_file_sha256_len",
        "ck_import_batch_file_sha256_hex",
        "ck_import_batch_counts_non_negative",
        "ck_import_batch_issue_counts_within_total",
        "ck_import_batch_rollback_deadline_after_commit",
    },
    "import_row": {
        "ck_import_row_row_no_positive",
        "ck_import_row_row_hash_len",
        "ck_import_row_row_hash_hex",
        "ck_import_row_error_has_no_target",
        "ck_import_row_unchanged_has_no_target",
    },
    "import_issue": set(),
    "import_change_log": {
        "ck_import_change_log_seq_positive",
        "ck_import_change_log_insert_has_no_before",
        "ck_import_change_log_update_has_before",
    },
}


@pytest.mark.parametrize("table_name", IMPORT_TABLES)
def test_check_constraints_present(table_name: str) -> None:
    names = {
        constraint.name
        for constraint in Base.metadata.tables[table_name].constraints
        if isinstance(constraint, CheckConstraint)
    }
    assert names == CHECK_NAMES[table_name]


def test_counters_default_to_zero_and_status_defaults_to_uploaded() -> None:
    table = Base.metadata.tables["import_batch"]
    for column in ("total_rows", "created_count", "updated_count", "unchanged_count", "error_count", "warning_count"):
        assert column in table.columns
        assert table.columns[column].server_default is not None
    assert table.columns["status"].server_default is not None
    assert "uploaded" in str(table.columns["status"].server_default.arg)


def test_row_numbers_are_positive_and_hashes_are_sha256() -> None:
    row = Base.metadata.tables["import_row"]
    assert row.columns["row_no"].nullable is False
    assert row.columns["row_hash"].type.length == 64
    batch = Base.metadata.tables["import_batch"]
    assert batch.columns["file_sha256"].type.length == 64
    assert batch.columns["file_name"].type.length == 255
    assert batch.columns["mapper_version"].type.length == 32


def test_no_unnamed_unique_constraints_other_than_indexes() -> None:
    for table_name in IMPORT_TABLES:
        for constraint in Base.metadata.tables[table_name].constraints:
            if isinstance(constraint, UniqueConstraint):
                assert constraint.name is not None


def test_mark_action_rejects_error_with_target() -> None:
    row = ImportRow(
        org_id=uuid.uuid4(),
        batch_id=uuid.uuid4(),
        row_no=1,
        raw_payload={"a": 1},
        row_hash="b" * 64,
    )
    row.mark_action(RowAction.create, target_table="member", target_id=uuid.uuid4())
    assert row.action is RowAction.create
    with pytest.raises(ValueError):
        row.mark_action(RowAction.error, target_table="member")
