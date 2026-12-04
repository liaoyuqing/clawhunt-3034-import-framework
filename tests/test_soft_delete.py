"""Soft delete: `deleted_at` marks a row, `not_deleted()` filters it out."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.db.models import ImportBatch, ImportChangeLog, ImportIssue, ImportRow

MODELS = (ImportBatch, ImportRow, ImportIssue, ImportChangeLog)


def _row() -> ImportRow:
    return ImportRow(
        org_id=uuid.uuid4(),
        batch_id=uuid.uuid4(),
        row_no=7,
        raw_payload={"member": "m-0001"},
        row_hash="c" * 64,
    )


def test_new_row_is_live() -> None:
    row = _row()
    assert row.deleted_at is None
    assert row.is_deleted is False


def test_soft_delete_marks_the_row() -> None:
    row = _row()
    moment = datetime(2026, 5, 6, 7, 8, 9, tzinfo=timezone.utc)
    assert row.soft_delete(moment) == moment
    assert row.deleted_at == moment
    assert row.is_deleted is True


def test_soft_delete_is_idempotent() -> None:
    row = _row()
    first = datetime(2026, 5, 6, 7, 8, 9, tzinfo=timezone.utc)
    second = datetime(2026, 6, 7, 8, 9, 10, tzinfo=timezone.utc)
    row.soft_delete(first)
    row.soft_delete(second)
    assert row.deleted_at == first


def test_restore_clears_the_mark() -> None:
    row = _row()
    row.soft_delete()
    row.restore()
    assert row.deleted_at is None
    assert row.is_deleted is False


def test_not_deleted_filters_the_row_out() -> None:
    statement = str(select(ImportRow.id).where(ImportRow.not_deleted()))
    assert "import_row.deleted_at IS NULL" in statement


@pytest.mark.parametrize("model", MODELS)
def test_every_model_exposes_the_soft_delete_api(model: type) -> None:
    assert hasattr(model, "soft_delete")
    assert hasattr(model, "restore")
    assert hasattr(model, "not_deleted")
    assert str(model.not_deleted()) == f"{model.__tablename__}.deleted_at IS NULL"


@pytest.mark.parametrize("model", MODELS)
def test_deleted_at_is_nullable_timestamp(model: type) -> None:
    column = model.__table__.columns["deleted_at"]
    assert column.nullable is True
    assert column.type.timezone is True


def test_live_row_selection_keeps_undeleted_rows_only() -> None:
    live = _row()
    removed = _row()
    removed.soft_delete()
    rows = [live, removed]
    visible = [row for row in rows if not row.is_deleted]
    assert visible == [live]
