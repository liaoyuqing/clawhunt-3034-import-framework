"""Offline self-check: no database, no network, no credentials.

Two independent sources are read and compared:

* the SQLAlchemy model metadata (imported from app.db.models), and
* the Alembic revision file, parsed with `ast` (never imported or executed).

The script fails with a non-zero exit code when the two disagree, when a
required column/index/enum is missing, or when the state machine loses a state,
a legal transition or the property that every state is reachable from
`uploaded`. It is therefore usable in CI or in a pre-flight review where no
PostgreSQL instance exists.

Usage:
    python scripts/offline_check.py
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import Enum as SAEnum  # noqa: E402

from app.db.base import UNIFIED_COLUMNS  # noqa: E402
from app.db.enums import (  # noqa: E402
    BatchStatus,
    ChangeOp,
    ImportSourceType,
    IssueSeverity,
    RowAction,
)
from app.db.models import IMPORT_TABLES, Base  # noqa: E402
from app.db.transitions import (  # noqa: E402
    LEGAL_TRANSITIONS,
    TERMINAL_STATES,
    TRANSITION_PAIRS,
    illegal_pairs,
)

MIGRATION_DIR = REPO_ROOT / "migrations" / "versions"

REQUIRED_INDEXES: dict[str, tuple[str, ...]] = {
    "ix_import_batch_org_source_sha": ("org_id", "source_type", "file_sha256"),
    "ix_import_row_batch_row_no": ("batch_id", "row_no"),
    "ix_import_row_target": ("target_table", "target_id"),
    "ix_import_change_log_target": ("target_table", "target_id"),
}

EXPECTED_ENUMS: dict[str, tuple[str, ...]] = {
    "import_source_type": tuple(member.value for member in ImportSourceType),
    "import_batch_status": tuple(member.value for member in BatchStatus),
    "import_row_action": tuple(member.value for member in RowAction),
    "import_issue_severity": tuple(member.value for member in IssueSeverity),
    "import_change_op": tuple(member.value for member in ChangeOp),
}


@dataclass
class MigrationFacts:
    """What the revision file claims, extracted without executing it."""

    path: Path
    revision: str
    down_revision: str | None
    created_tables: tuple[str, ...] = ()
    dropped_tables: tuple[str, ...] = ()
    created_indexes: tuple[str, ...] = ()
    dropped_indexes: tuple[str, ...] = ()
    columns: dict[str, tuple[str, ...]] = field(default_factory=dict)
    drop_order_reversed: bool = False
    drops_enum_types: bool = False


@dataclass
class Report:
    tables: tuple[str, ...]
    column_count: int
    index_count: int
    enum_count: int
    enum_value_count: int
    legal_transitions: int
    illegal_pairs: int
    terminal_states: int
    reachable_states: int
    migration: MigrationFacts
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def _first_str(node: ast.Call) -> str:
    if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
        return node.args[0].value
    return ""


def _module_constant(tree: ast.Module, name: str) -> str | None:
    """Resolve a module-level string/None constant such as `revision`."""
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id == name and isinstance(node.value, ast.Constant):
                value = node.value.value
                return None if value is None else str(value)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    value = node.value.value
                    return None if value is None else str(value)
    return None


def _function(tree: ast.Module, name: str) -> ast.FunctionDef | None:
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    return None


def parse_migration(path: Path) -> MigrationFacts:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    facts = MigrationFacts(
        path=path,
        revision=_module_constant(tree, "revision") or "",
        down_revision=_module_constant(tree, "down_revision"),
    )
    upgrade = _function(tree, "upgrade")
    downgrade = _function(tree, "downgrade")
    if upgrade is None or downgrade is None:
        return facts

    created: list[str] = []
    created_indexes: list[str] = []
    columns: dict[str, tuple[str, ...]] = {}
    for node in ast.walk(upgrade):
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node)
        if name == "create_table":
            table = _first_str(node)
            created.append(table)
            column_names = [
                _first_str(arg)
                for arg in node.args
                if isinstance(arg, ast.Call) and _call_name(arg) == "Column" and _first_str(arg)
            ]
            columns[table] = tuple(column_names)
        elif name == "create_index":
            created_indexes.append(_first_str(node))

    dropped: list[str] = []
    dropped_indexes: list[str] = []
    for node in ast.walk(downgrade):
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node)
        if name == "drop_table":
            dropped.append(_first_str(node))
        elif name == "drop_index":
            dropped_indexes.append(_first_str(node))

    facts.created_tables = tuple(created)
    facts.dropped_tables = tuple(dropped)
    facts.created_indexes = tuple(created_indexes)
    facts.dropped_indexes = tuple(dropped_indexes)
    facts.columns = columns
    facts.drop_order_reversed = bool(dropped) and tuple(reversed(dropped)) == tuple(created)

    for node in ast.walk(downgrade):
        if not isinstance(node, ast.For):
            continue
        iterated = node.iter
        if (
            isinstance(iterated, ast.Call)
            and _call_name(iterated) == "reversed"
            and iterated.args
            and isinstance(iterated.args[0], ast.Name)
            and iterated.args[0].id == "ENUM_TYPES"
        ):
            if any(
                isinstance(inner, ast.Call) and _call_name(inner) == "drop"
                for inner in ast.walk(node)
            ):
                facts.drops_enum_types = True
    return facts


def reachable_from_uploaded() -> set[BatchStatus]:
    seen: set[BatchStatus] = {BatchStatus.uploaded}
    frontier = [BatchStatus.uploaded]
    while frontier:
        source = frontier.pop()
        for target in LEGAL_TRANSITIONS[source]:
            if target not in seen:
                seen.add(target)
                frontier.append(target)
    return seen


def table_columns() -> dict[str, tuple[str, ...]]:
    return {
        name: tuple(column.name for column in Base.metadata.tables[name].columns)
        for name in IMPORT_TABLES
    }


def enum_columns() -> dict[str, tuple[str, ...]]:
    found: dict[str, tuple[str, ...]] = {}
    for name in IMPORT_TABLES:
        for column in Base.metadata.tables[name].columns:
            if isinstance(column.type, SAEnum) and column.type.native_enum:
                values = tuple(str(value) for value in column.type.enums)
                found[column.type.name] = values
    return found


def index_map() -> dict[str, tuple[str, ...]]:
    result: dict[str, tuple[str, ...]] = {}
    for name in IMPORT_TABLES:
        for index in Base.metadata.tables[name].indexes:
            result[index.name] = tuple(column.name for column in index.columns)
    return result


def validate(report: Report, migrations: Iterable[MigrationFacts]) -> None:
    problems = report.problems
    if report.tables != IMPORT_TABLES:
        problems.append(f"model tables {report.tables} != expected {IMPORT_TABLES}")

    for table, columns in table_columns().items():
        missing = [name for name in UNIFIED_COLUMNS if name not in columns]
        if missing:
            problems.append(f"{table} misses unified columns {missing}")

    indexes = index_map()
    for name, expected in REQUIRED_INDEXES.items():
        actual = indexes.get(name)
        if actual is None:
            problems.append(f"missing required index {name}")
        elif actual != expected:
            problems.append(f"index {name} covers {actual}, expected {expected}")

    enums = enum_columns()
    for name, expected in EXPECTED_ENUMS.items():
        actual = enums.get(name)
        if actual is None:
            problems.append(f"missing enum column type {name}")
        elif actual != expected:
            problems.append(f"enum {name} values {actual} != {expected}")

    if len(LEGAL_TRANSITIONS) != len(BatchStatus):
        problems.append(
            f"transition table has {len(LEGAL_TRANSITIONS)} states, enum has {len(BatchStatus)}"
        )
    for source, targets in LEGAL_TRANSITIONS.items():
        if source in targets:
            problems.append(f"self transition allowed on {source.value}")
    if len(reachable_from_uploaded()) != len(BatchStatus):
        missing = sorted(
            state.value for state in set(BatchStatus) - reachable_from_uploaded()
        )
        problems.append(f"states unreachable from uploaded: {missing}")

    files = sorted(MIGRATION_DIR.glob("*.py"))
    if len(files) != 1:
        problems.append(f"expected exactly one revision file, found {len(files)}")
    if not migrations:
        problems.append("no migration facts parsed")
    for facts in migrations:
        if facts.revision == "" or facts.down_revision is not None:
            problems.append(f"{facts.path.name}: revision chain is not a single root")
        if tuple(sorted(facts.created_tables)) != tuple(sorted(IMPORT_TABLES)):
            problems.append(
                f"{facts.path.name}: upgrade creates {facts.created_tables}"
            )
        if tuple(sorted(facts.dropped_tables)) != tuple(sorted(facts.created_tables)):
            problems.append(
                f"{facts.path.name}: downgrade drops {facts.dropped_tables}"
            )
        if not facts.drop_order_reversed:
            problems.append(
                f"{facts.path.name}: downgrade does not drop tables in reverse order"
            )
        if tuple(sorted(facts.dropped_indexes)) != tuple(sorted(facts.created_indexes)):
            problems.append(
                f"{facts.path.name}: downgrade drops {len(facts.dropped_indexes)} indexes "
                f"but upgrade created {len(facts.created_indexes)}"
            )
        for name in REQUIRED_INDEXES:
            if name not in facts.created_indexes:
                problems.append(f"{facts.path.name}: required index {name} not created")
        if not facts.drops_enum_types:
            problems.append(
                f"{facts.path.name}: downgrade does not drop the enum types"
            )
        model_columns = table_columns()
        for table, columns in facts.columns.items():
            if table not in model_columns:
                problems.append(f"{facts.path.name}: unknown table {table}")
                continue
            if set(columns) != set(model_columns[table]):
                missing = sorted(set(model_columns[table]) - set(columns))
                extra = sorted(set(columns) - set(model_columns[table]))
                problems.append(
                    f"{facts.path.name}: {table} columns differ, missing {missing}, extra {extra}"
                )


def main() -> int:
    migrations = [parse_migration(path) for path in sorted(MIGRATION_DIR.glob("*.py"))]
    tables = table_columns()
    indexes = index_map()
    enums = enum_columns()
    report = Report(
        tables=tuple(tables),
        column_count=sum(len(columns) for columns in tables.values()),
        index_count=len(indexes),
        enum_count=len(enums),
        enum_value_count=sum(len(values) for values in enums.values()),
        legal_transitions=len(TRANSITION_PAIRS),
        illegal_pairs=len(illegal_pairs()),
        terminal_states=len(TERMINAL_STATES),
        reachable_states=len(reachable_from_uploaded()),
        migration=migrations[0] if migrations else MigrationFacts(Path(""), "", None),
    )
    validate(report, migrations)

    for line in (
        f"TABLES={len(report.tables)}",
        f"COLUMNS={report.column_count}",
        f"INDEXES={report.index_count}",
        f"REQUIRED_INDEXES={len(REQUIRED_INDEXES)}",
        f"ENUM_TYPES={report.enum_count}",
        f"ENUM_VALUES={report.enum_value_count}",
        f"LEGAL_TRANSITIONS={report.legal_transitions}",
        f"ILLEGAL_PAIRS={report.illegal_pairs}",
        f"TERMINAL_STATES={report.terminal_states}",
        f"REACHABLE_STATES={report.reachable_states}",
        f"MIGRATION_REVISION={report.migration.revision}",
        f"MIGRATION_TABLES={len(report.migration.created_tables)}",
        f"MIGRATION_INDEXES={len(report.migration.created_indexes)}",
    ):
        print(line)

    if report.problems:
        for problem in report.problems:
            print(f"FAIL {problem}")
        print(f"OFFLINE_CHECK=FAIL problems={len(report.problems)}")
        return 1
    print("OFFLINE_CHECK=OK problems=0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
