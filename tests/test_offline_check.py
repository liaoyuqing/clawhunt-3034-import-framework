"""The offline self-check runs green, and its numbers match the models."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from scripts import offline_check

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "offline_check.py"


def test_script_exits_zero_and_prints_totals() -> None:
    completed = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    lines = dict(
        line.split("=", 1) for line in completed.stdout.splitlines() if "=" in line
    )
    assert lines["TABLES"] == "4"
    assert lines["COLUMNS"] == "65"
    assert lines["INDEXES"] == "10"
    assert lines["REQUIRED_INDEXES"] == "3"
    assert lines["ENUM_TYPES"] == "5"
    assert lines["ENUM_VALUES"] == "24"
    assert lines["LEGAL_TRANSITIONS"] == "16"
    assert lines["ILLEGAL_PAIRS"] == "105"
    assert lines["TERMINAL_STATES"] == "2"
    assert lines["REACHABLE_STATES"] == "11"
    assert lines["MIGRATION_TABLES"] == "4"
    assert lines["MIGRATION_INDEXES"] == "10"
    assert lines["OFFLINE_CHECK"] == "OK problems=0"


def test_checked_in_repository_has_no_failures() -> None:
    migrations = [
        offline_check.parse_migration(path)
        for path in sorted((REPO_ROOT / "migrations" / "versions").glob("*.py"))
    ]
    tables = offline_check.table_columns()
    indexes = offline_check.index_map()
    enums = offline_check.enum_columns()
    report = offline_check.Report(
        tables=tuple(tables),
        column_count=sum(len(columns) for columns in tables.values()),
        index_count=len(indexes),
        enum_count=len(enums),
        enum_value_count=sum(len(values) for values in enums.values()),
        legal_transitions=len(offline_check.TRANSITION_PAIRS),
        illegal_pairs=len(offline_check.illegal_pairs()),
        terminal_states=len(offline_check.TERMINAL_STATES),
        reachable_states=len(offline_check.reachable_from_uploaded()),
        migration=migrations[0],
    )
    offline_check.validate(report, migrations)
    assert report.problems == []
    assert report.ok is True
    assert report.column_count == 65


def test_validation_detects_a_broken_migration() -> None:
    migrations = [
        offline_check.parse_migration(path)
        for path in sorted((REPO_ROOT / "migrations" / "versions").glob("*.py"))
    ]
    broken = migrations[0]
    broken.created_tables = broken.created_tables[:-1]
    tables = offline_check.table_columns()
    indexes = offline_check.index_map()
    enums = offline_check.enum_columns()
    report = offline_check.Report(
        tables=tuple(tables),
        column_count=sum(len(columns) for columns in tables.values()),
        index_count=len(indexes),
        enum_count=len(enums),
        enum_value_count=sum(len(values) for values in enums.values()),
        legal_transitions=len(offline_check.TRANSITION_PAIRS),
        illegal_pairs=len(offline_check.illegal_pairs()),
        terminal_states=len(offline_check.TERMINAL_STATES),
        reachable_states=len(offline_check.reachable_from_uploaded()),
        migration=broken,
    )
    offline_check.validate(report, [broken])
    assert report.ok is False
    assert any("upgrade creates" in problem for problem in report.problems)
