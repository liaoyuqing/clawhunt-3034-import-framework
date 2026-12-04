"""Batch status machine: eleven states, an explicit legal-transition table and
a validator that refuses anything not in the table.

The table is deliberately data, not `if` chains: tests, the offline self-check
and the API layer all read the same object, so the documentation, the guard and
the tests cannot disagree.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from types import MappingProxyType
from typing import Final

from app.db.enums import BatchStatus

S = BatchStatus


class InvalidTransition(Exception):
    """Raised when a batch is asked to move to a status it cannot reach.

    Carries the machine-readable pieces so API handlers can answer 409 without
    parsing the message: `code`, `current`, `target`, `allowed`.
    """

    code: Final[str] = "invalid_transition"

    def __init__(
        self,
        current: BatchStatus,
        target: BatchStatus,
        allowed: Iterable[BatchStatus] = (),
    ) -> None:
        self.current = current
        self.target = target
        self.allowed = tuple(allowed)
        allowed_text = ", ".join(sorted(state.value for state in self.allowed)) or "none"
        super().__init__(
            f"invalid_transition: {current.value} -> {target.value}; allowed from "
            f"{current.value}: {allowed_text}"
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "current": self.current.value,
            "target": self.target.value,
            "allowed": sorted(state.value for state in self.allowed),
        }


LEGAL_TRANSITIONS: Final[Mapping[BatchStatus, frozenset[BatchStatus]]] = MappingProxyType(
    {
        S.uploaded: frozenset({S.parsed, S.cancelled}),
        S.parsed: frozenset({S.dry_run_ready, S.dry_run_failed, S.cancelled}),
        S.dry_run_ready: frozenset({S.committing, S.cancelled}),
        S.dry_run_failed: frozenset({S.parsed, S.cancelled}),
        S.committing: frozenset({S.committed, S.partially_failed, S.cancelled}),
        S.committed: frozenset({S.rolling_back}),
        S.partially_failed: frozenset({S.rolling_back}),
        S.rolling_back: frozenset({S.rolled_back, S.rollback_partial}),
        S.rolled_back: frozenset(),
        S.rollback_partial: frozenset({S.rolling_back}),
        S.cancelled: frozenset(),
    }
)

TERMINAL_STATES: Final[frozenset[BatchStatus]] = frozenset(
    state for state, targets in LEGAL_TRANSITIONS.items() if not targets
)

TRANSITION_PAIRS: Final[tuple[tuple[BatchStatus, BatchStatus], ...]] = tuple(
    sorted(
        ((source, target) for source, targets in LEGAL_TRANSITIONS.items() for target in targets),
        key=lambda pair: (pair[0].value, pair[1].value),
    )
)


def next_states(current: BatchStatus) -> frozenset[BatchStatus]:
    """Statuses reachable from `current` in one step (empty set for terminals)."""
    return LEGAL_TRANSITIONS[current]


def can_transition(current: BatchStatus, target: BatchStatus) -> bool:
    """True only for a pair present in the legal table; same-state is never legal."""
    return target in LEGAL_TRANSITIONS[current]


def validate_transition(current: BatchStatus, target: BatchStatus) -> BatchStatus:
    """Return `target` when the move is legal, otherwise raise InvalidTransition."""
    if not can_transition(current, target):
        raise InvalidTransition(current, target, LEGAL_TRANSITIONS[current])
    return target


def is_terminal(current: BatchStatus) -> bool:
    return current in TERMINAL_STATES


def illegal_pairs() -> tuple[tuple[BatchStatus, BatchStatus], ...]:
    """Every same-or-different pair absent from the legal table (121 - 17 = 104)."""
    legal = set(TRANSITION_PAIRS)
    return tuple(
        (source, target)
        for source in BatchStatus
        for target in BatchStatus
        if (source, target) not in legal
    )
