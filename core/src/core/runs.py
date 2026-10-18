"""Runs: start a run of a mandate's request, end it, and read the latest one (D15, contracts
§4 "Watching", §5 "Run").

A run is a job row in Postgres; `running` is work the background worker will pick up.
start_run inserts a running run and returns its `run_<16 hex>` id; a mandate already
running is refused as RunInProgress, by the `runs_one_running` index, however two requests
overlap. It does not read the mandate's status: its callers decide which mandates may run.
complete_run and fail_run end a running run; one already ended is RunNotRunning. An outcome
and reason that don't go together are refused by the `runs_shape` check alone, as psycopg's
CheckViolation. latest_run answers the run with the highest `run_seq` in the contract's run
shape. is_watching is pure: a mandate watches while it is APPROVED, not expired, and its
latest run ended `no_match` or `blocked` (C22, D40). A running run has no outcome, so a
mandate with a run in progress is never watching.

Lines marked `# rule:` are each guarded by a deletion test.
"""

import secrets
from datetime import UTC, datetime
from typing import Literal

from psycopg import Connection, errors
from psycopg.rows import dict_row

from core.mandates import _format_time

_INSERT_RUN = (
    "INSERT INTO runs (run_id, intent_id, trigger, state, started_at)"
    " VALUES (%s, %s, %s, 'running', %s)"
)
_LOCK_RUN = "SELECT run_id, state FROM runs WHERE run_id = %s FOR UPDATE"
_END_RUN = (
    "UPDATE runs SET state = %s, outcome = %s, reason = %s, ended_at = %s WHERE run_id = %s"
)
_LATEST_RUN = (
    "SELECT run_id, trigger, state, outcome, reason, started_at, ended_at FROM runs"
    " WHERE intent_id = %s"
    " ORDER BY run_seq DESC"  # rule: latest_run_first
    " LIMIT 1"
)

# The latest run's outcomes that leave an APPROVED mandate watching for a price drop.
_WATCH_OUTCOMES = frozenset(
    {
        "no_match",  # rule: watch_after_no_match
        "blocked",  # rule: watch_after_blocked
    }
)


class RunInProgress(Exception):
    """The mandate already has a running run."""


class RunNotRunning(Exception):
    """The run has already ended."""


class RunNotFound(LookupError):
    """No run has this id."""


def start_run(
    conn: Connection,
    intent_id: str,
    *,
    trigger: Literal["user", "price_drop"],
    now: datetime,
) -> str:
    """Store a running run of the mandate and return its run_id.

    Raises TypeError for a `now` without a timezone, before any write, and RunInProgress
    when the mandate already has a running run. Inside a caller's transaction the block is a
    savepoint, rolled back before RunInProgress reaches the caller.
    """
    _require_aware(now)
    run_id = "run_" + secrets.token_hex(8)
    try:
        with conn.transaction():
            conn.execute(_INSERT_RUN, [run_id, intent_id, trigger, now])
    except errors.UniqueViolation as e:
        raise RunInProgress(intent_id) from e
    return run_id


def complete_run(
    conn: Connection,
    run_id: str,
    *,
    outcome: str,
    reason: str | None = None,
    now: datetime,
) -> None:
    """End a running run as `completed` with its outcome and reason."""
    _end_run(conn, run_id, state="completed", outcome=outcome, reason=reason, now=now)


def fail_run(conn: Connection, run_id: str, *, reason: str, now: datetime) -> None:
    """End a running run as `failed`, with no outcome."""
    _end_run(conn, run_id, state="failed", outcome=None, reason=reason, now=now)


def latest_run(conn: Connection, intent_id: str) -> dict | None:
    """The mandate's run with the highest run_seq, in the contract's run shape, or None."""
    row = conn.cursor(row_factory=dict_row).execute(_LATEST_RUN, [intent_id]).fetchone()
    if row is None:
        return None
    return {
        "run_id": row["run_id"],
        "trigger": row["trigger"],
        "state": row["state"],
        "outcome": row["outcome"],
        "reason": row["reason"],
        "started_at": _format_time(row["started_at"].astimezone(UTC)),
        "ended_at": (
            _format_time(row["ended_at"].astimezone(UTC)) if row["ended_at"] is not None else None
        ),
    }


def is_watching(status: str, *, expired: bool, latest: dict | None) -> bool:
    """Whether the mandate waits for a price drop (contracts §4 "Watching", C22)."""
    checks = [
        status == "APPROVED",  # rule: watching_approved_only
        not expired,  # rule: watching_not_expired
        latest is not None and latest["outcome"] in _WATCH_OUTCOMES,  # noqa: E501  # rule: watching_needs_watch_outcome
    ]
    return all(checks)


def _end_run(
    conn: Connection,
    run_id: str,
    *,
    state: str,
    outcome: str | None,
    reason: str | None,
    now: datetime,
) -> None:
    """Lock the run, refuse one that is missing or already ended, then end it.

    Raises TypeError for a `now` without a timezone, RunNotFound, RunNotRunning, and
    psycopg's CheckViolation for a shape `runs_shape` refuses.
    """
    _require_aware(now)
    with conn.transaction():
        row = conn.cursor(row_factory=dict_row).execute(_LOCK_RUN, [run_id]).fetchone()
        if row is None:
            raise RunNotFound(run_id)
        if row["state"] != "running":  # rule: finish_only_running
            raise RunNotRunning(run_id)
        conn.execute(_END_RUN, [state, outcome, reason, now, run_id])


def _require_aware(now: datetime) -> None:
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise TypeError(f"now must be a timezone-aware datetime, got {now!r}")
