"""Batch status machine: eleven states, seventeen legal moves, everything else refused."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.db.enums import BatchStatus
from app.db.models import ImportBatch
from app.db.transitions import (
    LEGAL_TRANSITIONS,
    TERMINAL_STATES,
    TRANSITION_PAIRS,
    InvalidTransition,
    can_transition,
    illegal_pairs,
    is_terminal,
    next_states,
    validate_transition,
)

LEGAL_PAIRS = [
    (BatchStatus.uploaded, BatchStatus.parsed),
    (BatchStatus.uploaded, BatchStatus.cancelled),
    (BatchStatus.parsed, BatchStatus.dry_run_ready),
    (BatchStatus.parsed, BatchStatus.dry_run_failed),
    (BatchStatus.parsed, BatchStatus.cancelled),
    (BatchStatus.dry_run_ready, BatchStatus.committing),
    (BatchStatus.dry_run_ready, BatchStatus.cancelled),
    (BatchStatus.dry_run_failed, BatchStatus.parsed),
    (BatchStatus.dry_run_failed, BatchStatus.cancelled),
    (BatchStatus.committing, BatchStatus.committed),
    (BatchStatus.committing, BatchStatus.partially_failed),
    (BatchStatus.committing, BatchStatus.cancelled),
    (BatchStatus.committed, BatchStatus.rolling_back),
    (BatchStatus.partially_failed, BatchStatus.rolling_back),
    (BatchStatus.rolling_back, BatchStatus.rolled_back),
    (BatchStatus.rolling_back, BatchStatus.rollback_partial),
    (BatchStatus.rollback_partial, BatchStatus.rolling_back),
]

ILLEGAL_PAIRS = [
    (BatchStatus.uploaded, BatchStatus.committed),
    (BatchStatus.uploaded, BatchStatus.dry_run_ready),
    (BatchStatus.uploaded, BatchStatus.committing),
    (BatchStatus.parsed, BatchStatus.committing),
    (BatchStatus.parsed, BatchStatus.committed),
    (BatchStatus.dry_run_ready, BatchStatus.committed),
    (BatchStatus.dry_run_failed, BatchStatus.committing),
    (BatchStatus.committing, BatchStatus.rolling_back),
    (BatchStatus.committed, BatchStatus.rolled_back),
    (BatchStatus.committed, BatchStatus.cancelled),
    (BatchStatus.rolled_back, BatchStatus.rolling_back),
    (BatchStatus.rolled_back, BatchStatus.committed),
    (BatchStatus.cancelled, BatchStatus.parsed),
    (BatchStatus.rollback_partial, BatchStatus.rolled_back),
    (BatchStatus.partially_failed, BatchStatus.committed),
    (BatchStatus.committing, BatchStatus.uploaded),
    (BatchStatus.committing, BatchStatus.dry_run_ready),
]


def _batch(status: BatchStatus) -> ImportBatch:
    batch = ImportBatch(
        org_id="00000000-0000-0000-0000-000000000001",
        source_type="member_roster",
        file_name="roster-2024-09.xlsx",
        file_sha256="a" * 64,
        mapper_version="v1",
    )
    batch.status = status
    return batch


def test_state_enum_has_eleven_members() -> None:
    assert len(BatchStatus) == 11
    assert {state.value for state in BatchStatus} == {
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
    }


def test_transition_table_covers_every_state() -> None:
    assert set(LEGAL_TRANSITIONS) == set(BatchStatus)


def test_legal_transition_count_is_seventeen() -> None:
    assert len(TRANSITION_PAIRS) == 17
    assert set(TRANSITION_PAIRS) == set(LEGAL_PAIRS)


def test_illegal_pair_count_is_104() -> None:
    assert len(illegal_pairs()) == 121 - 17


@pytest.mark.parametrize(("source", "target"), LEGAL_PAIRS)
def test_legal_transition_is_accepted(source: BatchStatus, target: BatchStatus) -> None:
    assert can_transition(source, target) is True
    assert target in next_states(source)
    assert validate_transition(source, target) is target


@pytest.mark.parametrize(("source", "target"), LEGAL_PAIRS)
def test_legal_transition_moves_the_batch(source: BatchStatus, target: BatchStatus) -> None:
    batch = _batch(source)
    assert batch.transition_to(target) is target
    assert batch.status is target


@pytest.mark.parametrize(("source", "target"), ILLEGAL_PAIRS)
def test_illegal_transition_raises(source: BatchStatus, target: BatchStatus) -> None:
    assert can_transition(source, target) is False
    with pytest.raises(InvalidTransition):
        validate_transition(source, target)


@pytest.mark.parametrize(("source", "target"), ILLEGAL_PAIRS)
def test_illegal_transition_leaves_status_untouched(
    source: BatchStatus, target: BatchStatus
) -> None:
    batch = _batch(source)
    with pytest.raises(InvalidTransition):
        batch.transition_to(target)
    assert batch.status is source


@pytest.mark.parametrize("state", list(BatchStatus))
def test_same_state_is_never_legal(state: BatchStatus) -> None:
    assert can_transition(state, state) is False
    with pytest.raises(InvalidTransition):
        validate_transition(state, state)


@pytest.mark.parametrize("state", [BatchStatus.rolled_back, BatchStatus.cancelled])
def test_terminal_states_have_no_successors(state: BatchStatus) -> None:
    assert next_states(state) == frozenset()
    assert is_terminal(state) is True
    with pytest.raises(InvalidTransition):
        validate_transition(state, BatchStatus.parsed)


def test_exactly_two_terminal_states() -> None:
    assert TERMINAL_STATES == frozenset({BatchStatus.rolled_back, BatchStatus.cancelled})
    assert {state for state in BatchStatus if is_terminal(state)} == TERMINAL_STATES


def test_every_state_is_reachable_from_uploaded() -> None:
    seen = {BatchStatus.uploaded}
    frontier = [BatchStatus.uploaded]
    while frontier:
        for target in next_states(frontier.pop()):
            if target not in seen:
                seen.add(target)
                frontier.append(target)
    assert seen == set(BatchStatus)


def test_no_self_loops_in_table() -> None:
    assert [pair for pair in TRANSITION_PAIRS if pair[0] is pair[1]] == []


def test_invalid_transition_payload() -> None:
    error = InvalidTransition(
        BatchStatus.uploaded, BatchStatus.committed, next_states(BatchStatus.uploaded)
    )
    assert error.code == "invalid_transition"
    assert error.as_dict() == {
        "code": "invalid_transition",
        "current": "uploaded",
        "target": "committed",
        "allowed": ["cancelled", "parsed"],
    }
    message = str(error)
    assert "uploaded -> committed" in message
    assert "cancelled, parsed" in message


def test_raised_error_carries_machine_readable_fields() -> None:
    with pytest.raises(InvalidTransition) as excinfo:
        validate_transition(BatchStatus.committed, BatchStatus.uploaded)
    error = excinfo.value
    assert error.current is BatchStatus.committed
    assert error.target is BatchStatus.uploaded
    assert error.allowed == (BatchStatus.rolling_back,)
    assert error.as_dict()["allowed"] == ["rolling_back"]


def test_transition_table_is_immutable() -> None:
    with pytest.raises(TypeError):
        LEGAL_TRANSITIONS[BatchStatus.uploaded] = frozenset()  # type: ignore[index]


def test_status_becomes_dry_run_ready_stamps_dry_run_at() -> None:
    moment = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    batch = _batch(BatchStatus.parsed)
    batch.transition_to(BatchStatus.dry_run_ready, at=moment)
    assert batch.dry_run_at == moment
    assert batch.committed_at is None


def test_status_becomes_committed_stamps_commit_and_deadline() -> None:
    moment = datetime(2026, 2, 3, 4, 5, 6, tzinfo=timezone.utc)
    batch = _batch(BatchStatus.committing)
    batch.transition_to(BatchStatus.committed, at=moment)
    assert batch.committed_at == moment
    assert batch.rollback_deadline == moment


def test_status_becomes_rolled_back_stamps_rolled_back_at() -> None:
    moment = datetime(2026, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
    batch = _batch(BatchStatus.rolling_back)
    batch.transition_to(BatchStatus.rolled_back, at=moment)
    assert batch.rolled_back_at == moment


def test_allowed_next_states_property() -> None:
    batch = _batch(BatchStatus.parsed)
    assert batch.allowed_next_states == frozenset(
        {BatchStatus.dry_run_ready, BatchStatus.dry_run_failed, BatchStatus.cancelled}
    )
    assert batch.can_transition_to(BatchStatus.dry_run_ready) is True
    assert batch.can_transition_to(BatchStatus.committed) is False
