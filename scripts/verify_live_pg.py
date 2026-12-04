"""Live verification against PostgreSQL 16: schema, indexes, enums, and refusal probes.

Every refusal probe asserts that the database or the model *rejects* something.
The script exits non-zero when a probe unexpectedly succeeds, so it fails for
the right reason instead of merely printing a table.

Usage:
    export IMPORT_DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:<port>/<db>'
    python scripts/verify_live_pg.py

The script never prints or stores the URL. All writes happen inside a single
transaction that is rolled back at the end, so the database is left untouched.
"""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.db.base import UNIFIED_COLUMNS  # noqa: E402
from app.db.models import (  # noqa: E402
    IMPORT_TABLES,
    ImportBatch,
    ImportChangeLog,
    ImportIssue,
    ImportRow,
)
from app.db.session import get_engine  # noqa: E402

REQUIRED_INDEXES = {
    "ix_import_batch_org_source_sha": ("import_batch", ("org_id", "source_type", "file_sha256")),
    "ix_import_row_batch_row_no": ("import_row", ("batch_id", "row_no")),
    "ix_import_row_target": ("import_row", ("target_table", "target_id")),
    "ix_import_change_log_target": ("import_change_log", ("target_table", "target_id")),
}

EXPECTED_ENUMS = {
    "import_source_type": 5,
    "import_batch_status": 11,
    "import_row_action": 4,
    "import_issue_severity": 2,
    "import_change_op": 2,
}

FAILURES: list[str] = []
CHECKS = 0
PROBES = 0


def check(label: str, condition: bool, detail: str = "") -> None:
    global CHECKS
    CHECKS += 1
    if condition:
        print(f"PASS {label} {detail}".rstrip())
    else:
        FAILURES.append(f"{label} {detail}".rstrip())
        print(f"FAIL {label} {detail}".rstrip())


def seed_batch(connection) -> uuid.UUID:
    batch = ImportBatch(
        org_id=uuid.uuid4(),
        site_id=None,
        source_type="member_roster",
        file_name="roster-2026-01.xlsx",
        file_sha256="d" * 64,
        sheet_name="Sheet1",
        mapper_version="v1",
        mapping_override={"columns": {"name": "member_name"}},
        total_rows=3,
    )
    session = Session(bind=connection)
    session.add(batch)
    session.flush()
    return batch.id


def probe(connection, label: str, statement: str, params: dict | None = None) -> None:
    """Run a statement that must be rejected; a successful run is a failure."""
    global PROBES
    PROBES += 1
    savepoint = connection.begin_nested()
    try:
        connection.execute(text(statement), params or {})
    except IntegrityError as error:
        savepoint.rollback()
        print(f"PASS {label} sqlstate={getattr(error.orig, 'sqlstate', 'unknown')}")
        return
    savepoint.rollback()
    FAILURES.append(f"{label} was accepted but should be rejected")
    print(f"FAIL {label} accepted but should be rejected")


def main() -> int:
    if not os.environ.get("IMPORT_DATABASE_URL"):
        print(
            "SKIP verify_live_pg: IMPORT_DATABASE_URL is not set; live checks were skipped. "
            "Offline self-check (scripts/offline_check.py) and the unit tests do not need it."
        )
        print("LIVE_CHECK=SKIPPED")
        return 0
    engine = get_engine()
    with engine.connect() as connection:
        with connection.begin():
            version = connection.execute(text("show server_version")).scalar_one()
            check(
                "server_version_major",
                str(version).split(".")[0] == "16",
                f"postgresql={version}",
            )
            revision = connection.execute(
                text("select version_num from alembic_version")
            ).scalar_one_or_none()
            check("alembic_head", revision == "0001", f"version_num={revision}")

            live_tables = {
                row[0]
                for row in connection.execute(
                    text(
                        "select table_name from information_schema.tables "
                        "where table_schema = 'public' and table_type = 'BASE TABLE'"
                    )
                )
            }
            check(
                "table_set",
                set(IMPORT_TABLES) <= live_tables,
                f"found={sorted(set(IMPORT_TABLES) & live_tables)}",
            )

            for table_name in IMPORT_TABLES:
                columns = {
                    row[0]
                    for row in connection.execute(
                        text(
                            "select column_name from information_schema.columns "
                            "where table_schema = 'public' and table_name = :name"
                        ),
                        {"name": table_name},
                    )
                }
                check(
                    f"columns_{table_name}",
                    columns == {
                        column.name
                        for column in ImportBatch.metadata.tables[table_name].columns
                    },
                    f"count={len(columns)}",
                )
                check(
                    f"unified_columns_{table_name}",
                    set(UNIFIED_COLUMNS) <= columns,
                    f"count={len(set(UNIFIED_COLUMNS) & columns)}",
                )

            index_rows = connection.execute(
                text(
                    "select indexname, tablename, indexdef from pg_indexes "
                    "where schemaname = 'public'"
                )
            ).fetchall()
            index_map = {row[0]: (row[1], row[2]) for row in index_rows}
            for index_name, (table_name, columns) in REQUIRED_INDEXES.items():
                entry = index_map.get(index_name)
                ok = entry is not None and entry[0] == table_name
                if ok:
                    definition = entry[1]
                    ok = all(f'"{column}"' in definition or column in definition for column in columns)
                check(f"index_{index_name}", ok, f"table={table_name}")

            enum_rows = connection.execute(
                text(
                    "select t.typname, count(e.enumlabel) from pg_type t "
                    "join pg_enum e on e.enumtypid = t.oid "
                    "where t.typname = any(:names) group by t.typname"
                ),
                {"names": list(EXPECTED_ENUMS)},
            ).fetchall()
            enum_map = {row[0]: int(row[1]) for row in enum_rows}
            check("enum_type_count", enum_map == EXPECTED_ENUMS, f"values={enum_map}")

            foreign_keys = connection.execute(
                text(
                    "select conname, confdeltype from pg_constraint "
                    "where contype = 'f' and connamespace = 'public'::regnamespace"
                )
            ).fetchall()
            fk_map = {row[0]: row[1] for row in foreign_keys}
            expected_fks = {
                "fk_import_row_batch_id": "r",
                "fk_import_issue_row_id": "r",
                "fk_import_change_log_batch_id": "r",
            }
            check("foreign_keys", fk_map == expected_fks, f"found={sorted(fk_map)}")

            batch_id = seed_batch(connection)
            seed_row = ImportRow(
                org_id=uuid.uuid4(),
                batch_id=batch_id,
                row_no=1,
                raw_payload={"member": "m-0001", "name": "测试会员"},
                cleaned_payload={"member": "m-0001"},
                row_hash="e" * 64,
                action="create",
                target_table="member",
            )
            session = Session(bind=connection)
            session.add(seed_row)
            session.flush()
            row_id = seed_row.id

            probe(
                connection,
                "reject_hard_delete_batch_with_children",
                "delete from import_batch where id = :batch",
                {"batch": batch_id},
            )
            probe(
                connection,
                "reject_short_sha256",
                "insert into import_batch (id, org_id, source_type, file_name, file_sha256,"
                " mapper_version, created_at, updated_at)"
                " values (gen_random_uuid(), gen_random_uuid(), 'member_roster', 'x.xlsx',"
                " 'abc', 'v1', now(), now())",
            )
            probe(
                connection,
                "reject_uppercase_sha256",
                "insert into import_batch (id, org_id, source_type, file_name, file_sha256,"
                " mapper_version, created_at, updated_at)"
                " values (gen_random_uuid(), gen_random_uuid(), 'member_roster', 'x.xlsx',"
                " upper('d' || repeat('0', 63)), 'v1', now(), now())",
            )
            probe(
                connection,
                "reject_negative_counts",
                "insert into import_batch (id, org_id, source_type, file_name, file_sha256,"
                " mapper_version, created_at, updated_at, total_rows, error_count)"
                " values (gen_random_uuid(), gen_random_uuid(), 'member_roster', 'x.xlsx',"
                " repeat('d', 64), 'v1', now(), now(), -1, 0)",
            )
            probe(
                connection,
                "reject_issues_beyond_total_rows",
                "insert into import_batch (id, org_id, source_type, file_name, file_sha256,"
                " mapper_version, created_at, updated_at, total_rows, error_count)"
                " values (gen_random_uuid(), gen_random_uuid(), 'member_roster', 'x.xlsx',"
                " repeat('f', 64), 'v1', now(), now(), 1, 2)",
            )
            probe(
                connection,
                "reject_rollback_deadline_before_commit",
                "insert into import_batch (id, org_id, source_type, file_name, file_sha256,"
                " mapper_version, created_at, updated_at, committed_at, rollback_deadline)"
                " values (gen_random_uuid(), gen_random_uuid(), 'member_roster', 'x.xlsx',"
                " repeat('a', 64), 'v1', now(), now(), now(), now() - interval '1 day')",
            )
            probe(
                connection,
                "reject_duplicate_row_no",
                "insert into import_row (id, org_id, batch_id, row_no, raw_payload, row_hash,"
                " created_at, updated_at)"
                " values (gen_random_uuid(), gen_random_uuid(), :batch, 1, '{}'::jsonb,"
                " repeat('e', 64), now(), now())",
                {"batch": batch_id},
            )
            probe(
                connection,
                "reject_zero_row_no",
                "insert into import_row (id, org_id, batch_id, row_no, raw_payload, row_hash,"
                " created_at, updated_at)"
                " values (gen_random_uuid(), gen_random_uuid(), :batch, 0, '{}'::jsonb,"
                " repeat('e', 64), now(), now())",
                {"batch": batch_id},
            )
            probe(
                connection,
                "reject_issue_for_unknown_row",
                "insert into import_issue (id, org_id, row_id, severity, code, message,"
                " created_at, updated_at)"
                " values (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), 'error',"
                " 'E001', 'unknown row', now(), now())",
            )
            probe(
                connection,
                "reject_change_log_update_without_before",
                "insert into import_change_log (id, org_id, batch_id, target_table, target_id,"
                " op, after_snapshot, seq, created_at, updated_at)"
                " values (gen_random_uuid(), gen_random_uuid(), :batch, 'member',"
                " gen_random_uuid(), 'update', '{}'::jsonb, 1, now(), now())",
                {"batch": batch_id},
            )
            connection.execute(
                text(
                    "insert into import_change_log (id, org_id, batch_id, target_table,"
                    " target_id, op, after_snapshot, seq, created_at, updated_at)"
                    " values (gen_random_uuid(), gen_random_uuid(), :batch, 'member',"
                    " gen_random_uuid(), 'insert', '{}'::jsonb, 1, now(), now())"
                ),
                {"batch": batch_id},
            )
            probe(
                connection,
                "reject_duplicate_change_seq",
                "insert into import_change_log (id, org_id, batch_id, target_table, target_id,"
                " op, after_snapshot, seq, created_at, updated_at)"
                " values (gen_random_uuid(), gen_random_uuid(), :batch, 'member',"
                " gen_random_uuid(), 'insert', '{}'::jsonb, 1, now(), now())",
                {"batch": batch_id},
            )
            probe(
                connection,
                "reject_insert_with_before_snapshot",
                "insert into import_change_log (id, org_id, batch_id, target_table, target_id,"
                " op, before_snapshot, after_snapshot, seq, created_at, updated_at)"
                " values (gen_random_uuid(), gen_random_uuid(), :batch, 'member',"
                " gen_random_uuid(), 'insert', '{}'::jsonb, '{}'::jsonb, 2, now(), now())",
                {"batch": batch_id},
            )
            probe(
                connection,
                "reject_zero_change_seq",
                "insert into import_change_log (id, org_id, batch_id, target_table, target_id,"
                " op, after_snapshot, seq, created_at, updated_at)"
                " values (gen_random_uuid(), gen_random_uuid(), :batch, 'member',"
                " gen_random_uuid(), 'insert', '{}'::jsonb, 0, now(), now())",
                {"batch": batch_id},
            )

            session = Session(bind=connection)
            row = session.get(ImportRow, row_id)
            assert row is not None
            live_before = session.query(ImportRow).filter(ImportRow.not_deleted()).count()
            row.soft_delete()
            session.flush()
            live_after = session.query(ImportRow).filter(ImportRow.not_deleted()).count()
            total_after = session.query(ImportRow).count()
            check(
                "soft_delete_hides_only_live_rows",
                live_before >= 1 and live_after == live_before - 1 and total_after >= live_before,
                f"live_before={live_before} live_after={live_after} total={total_after}",
            )
            row.restore()
            session.flush()
            live_restored = session.query(ImportRow).filter(ImportRow.not_deleted()).count()
            check("soft_delete_restore", live_restored == live_before, f"live={live_restored}")

            connection.execute(
                text("delete from import_issue where row_id = :row"), {"row": row_id}
            )
            connection.rollback()
        connection.rollback()

    print(f"CHECKS={CHECKS}")
    print(f"REFUSAL_PROBES={PROBES}")
    if FAILURES:
        for failure in FAILURES:
            print(f"FAIL {failure}")
        print(f"LIVE_CHECK=FAIL failures={len(FAILURES)}")
        return 1
    print("LIVE_CHECK=OK failures=0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
