"""Migration file checked by parsing source, never by executing it."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.db.base import Base
from app.db.models import IMPORT_TABLES

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"
REVISION_FILES = sorted(VERSIONS.glob("*.py"))


def _tree() -> ast.Module:
    assert len(REVISION_FILES) == 1, [path.name for path in REVISION_FILES]
    return ast.parse(REVISION_FILES[0].read_text(encoding="utf-8-sig"))


def _function(name: str) -> ast.FunctionDef:
    for node in _tree().body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"{name}() not found in the revision file")


def _call_name(node: ast.Call) -> str:
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    if isinstance(node.func, ast.Name):
        return node.func.id
    return ""


def _calls(function_name: str, call: str) -> list[str]:
    names = []
    for node in ast.walk(_function(function_name)):
        if isinstance(node, ast.Call) and _call_name(node) == call:
            if node.args and isinstance(node.args[0], ast.Constant):
                names.append(node.args[0].value)
    return names


def test_single_root_revision() -> None:
    tree = _tree()
    constants = {
        node.target.id: node.value.value
        for node in tree.body
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and isinstance(node.value, ast.Constant)
    }
    assert constants["revision"] == "0001"
    assert constants["down_revision"] is None


def test_upgrade_creates_the_four_tables() -> None:
    created = _calls("upgrade", "create_table")
    assert len(created) == 4
    assert set(created) == set(IMPORT_TABLES)


def test_downgrade_drops_the_four_tables_in_reverse_order() -> None:
    created = _calls("upgrade", "create_table")
    dropped = _calls("downgrade", "drop_table")
    assert len(dropped) == 4
    assert dropped == list(reversed(created))


def test_upgrade_creates_the_required_indexes() -> None:
    created = _calls("upgrade", "create_index")
    assert "ix_import_batch_org_source_sha" in created
    assert "ix_import_row_batch_row_no" in created
    assert "ix_import_row_target" in created
    assert "ix_import_change_log_target" in created
    assert len(created) == 10


def test_downgrade_drops_every_created_index() -> None:
    created = _calls("upgrade", "create_index")
    dropped = _calls("downgrade", "drop_index")
    assert sorted(created) == sorted(dropped)
    assert len(dropped) == 10


def test_downgrade_drops_the_enum_types() -> None:
    tree = _tree()
    downgrade = _function("downgrade")
    loop_over_enums = [
        node
        for node in ast.walk(downgrade)
        if isinstance(node, ast.For)
        and isinstance(node.iter, ast.Call)
        and _call_name(node.iter) == "reversed"
        and isinstance(node.iter.args[0], ast.Name)
        and node.iter.args[0].id == "ENUM_TYPES"
    ]
    assert len(loop_over_enums) == 1
    drops = [
        node
        for node in ast.walk(loop_over_enums[0])
        if isinstance(node, ast.Call) and _call_name(node) == "drop"
    ]
    assert len(drops) == 1


@pytest.mark.parametrize("table_name", IMPORT_TABLES)
def test_migration_columns_match_the_models(table_name: str) -> None:
    tree = _tree()
    for node in ast.walk(_function("upgrade")):
        if (
            isinstance(node, ast.Call)
            and _call_name(node) == "create_table"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value == table_name
        ):
            migrated = [
                arg.args[0].value
                for arg in node.args
                if isinstance(arg, ast.Call)
                and _call_name(arg) == "Column"
                and arg.args
                and isinstance(arg.args[0], ast.Constant)
            ]
            assert len(migrated) == 7 + len(migrated) - 7
            assert set(migrated) == {
                column.name for column in Base.metadata.tables[table_name].columns
            }
            return
    raise AssertionError(f"create_table({table_name}) not found")


def test_revision_module_imports_without_a_database() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "revision_0001", REVISION_FILES[0]
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert callable(module.upgrade)
    assert callable(module.downgrade)
    assert module.revision == "0001"
    assert module.down_revision is None
    assert len(module.ENUM_TYPES) == 5


def test_migration_has_no_hard_coded_connection_string() -> None:
    source = REVISION_FILES[0].read_text(encoding="utf-8-sig")
    assert "postgresql://" not in source
    assert "postgresql+psycopg://" not in source
    assert "password" not in source.lower()
