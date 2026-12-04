"""Enumerations persisted as PostgreSQL native enum types.

Values are stored as the lower-case member values (values_callable) so that the
database representation matches the business vocabulary used in the API and in
the import templates.
"""

from __future__ import annotations

import enum

from sqlalchemy import Enum


class ImportSourceType(str, enum.Enum):
    """Where a batch came from; also the routing key for the row mapper."""

    member_roster = "member_roster"
    contract_ledger = "contract_ledger"
    lease_ledger = "lease_ledger"
    event_record = "event_record"
    interaction_record = "interaction_record"


class BatchStatus(str, enum.Enum):
    """Eleven states of a batch, from upload to rollback or cancellation."""

    uploaded = "uploaded"
    parsed = "parsed"
    dry_run_ready = "dry_run_ready"
    dry_run_failed = "dry_run_failed"
    committing = "committing"
    committed = "committed"
    partially_failed = "partially_failed"
    rolling_back = "rolling_back"
    rolled_back = "rolled_back"
    rollback_partial = "rollback_partial"
    cancelled = "cancelled"


class RowAction(str, enum.Enum):
    """What a committed batch would do with one staging row."""

    create = "create"
    update = "update"
    unchanged = "unchanged"
    error = "error"


class IssueSeverity(str, enum.Enum):
    """Severity of a row-level issue; only `error` blocks commit."""

    error = "error"
    warning = "warning"


class ChangeOp(str, enum.Enum):
    """Operation recorded for one business-table write."""

    insert = "insert"
    update = "update"


def enum_column(enum_cls: type[enum.Enum], *, name: str) -> Enum:
    """Build a native PG enum column type whose stored values are member values."""
    return Enum(
        enum_cls,
        name=name,
        native_enum=True,
        create_constraint=False,
        validate_strings=True,
        values_callable=lambda members: [member.value for member in members],
    )
