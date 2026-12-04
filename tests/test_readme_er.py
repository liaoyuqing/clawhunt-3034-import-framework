"""README 的 ER 图必须与模型元数据逐项对齐（AC4 的可数判据）。"""

import re
from pathlib import Path

import pytest

from app.db.models import IMPORT_TABLES as MODEL_TABLES
from app.db.models import ImportBatch, ImportChangeLog, ImportIssue, ImportRow

README = Path(__file__).resolve().parents[1] / "README.md"
MERMAID_BLOCK = re.compile(r"```mermaid\r?\n(.*?)```", re.S)
ENTITY_HEADER = re.compile(r"^\s{4}([a-z_]+)\s*\{\s*$", re.M)
RELATION = re.compile(
    r"^\s{4}([a-z_]+)\s+\|\|--o\{\s+([a-z_]+)\s*:\s*\"([^\"]+)\"\s*$", re.M
)
COLUMN_ROW = re.compile(r"^\s{8}\w+\s+(\w+)", re.M)
INDEX_ROW = re.compile(
    r"^\|\s*(ix_import_[a-z0-9_]+)\s*\|\s*([a-z_]+)\s*\|\s*\(([^)]*)\)\s*\|\s*(是|否)\s*\|\s*([^|]+?)\s*\|\s*$",
    re.M,
)


def _diagram() -> str:
    text = README.read_text(encoding="utf-8")
    blocks = MERMAID_BLOCK.findall(text)
    diagrams = [block for block in blocks if "erDiagram" in block]
    assert len(diagrams) == 1, f"README 里应有且只有一个 erDiagram 块，实际 {len(diagrams)}"
    return diagrams[0]


def test_readme_has_single_er_diagram() -> None:
    diagram = _diagram()
    assert diagram.splitlines()[0].strip() == "erDiagram"


def test_entities_match_model_tables() -> None:
    entities = set(ENTITY_HEADER.findall(_diagram()))
    assert entities == set(MODEL_TABLES)
    assert len(entities) == 4


def test_relations_match_foreign_keys() -> None:
    relations = {(child, parent) for parent, child, _ in RELATION.findall(_diagram())}

    expected: set[tuple[str, str]] = set()
    for model in (ImportBatch, ImportRow, ImportIssue, ImportChangeLog):
        table = model.__tablename__
        for fk in model.__table__.foreign_keys:
            expected.add((table, fk.column.table.name))
    assert relations == expected
    assert len(relations) == 3


def test_relations_declare_restrict() -> None:
    labels = [label for _, _, label in RELATION.findall(_diagram())]
    assert len(labels) == 3
    for label in labels:
        assert "RESTRICT" in label
        assert "CASCADE" not in label


def test_readme_index_table_matches_the_models() -> None:
    raw_rows = INDEX_ROW.findall(README.read_text(encoding="utf-8"))
    assert len(raw_rows) == 10, raw_rows
    listed = {
        name: (table, tuple(part.strip() for part in columns.split(",")), unique == "是", where)
        for name, table, columns, unique, where in raw_rows
    }
    expected = {
        index.name: (
            table_name,
            tuple(column.name for column in index.columns),
            bool(index.unique),
            "无",
        )
        for table_name in MODEL_TABLES
        for index in ImportBatch.metadata.tables[table_name].indexes
    }
    assert listed == expected
    assert listed["ix_import_row_target"][:2] == (
        "import_row",
        ("target_table", "target_id"),
    )


@pytest.mark.parametrize("table", sorted(MODEL_TABLES))
def test_entity_lists_id_primary_key(table: str) -> None:
    diagram = _diagram()
    start = diagram.index(f"    {table} {{")
    end = diagram.index("}", start)
    block = diagram[start:end]
    assert re.search(r"^\s{8}uuid id PK$", block, re.M)
    columns = set(COLUMN_ROW.findall(block))
    assert "deleted_at" in columns
    assert len(columns) >= 7
