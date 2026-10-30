"""A run's end and its final event commit together (D15, C27, C38, contracts §5 "Events
stream").

`execute_run` ends a run and appends its `run.completed` or `run.failed` in one transaction,
with the mandate locked `FOR KEY SHARE` first. Two tests lose the final event (a wrapper
around `events.append_event` raises on that one name) and check that the run's end rolled
back with it: a lost `run.completed` reaches the crash handler, which fails the run as
`internal_error` with its own `run.failed`; a lost `run.failed` leaves the run `running` and
propagates. Two tests probe the mandate with `FOR UPDATE NOWAIT` from another connection
just before the run row is ended, and expect it refused: the end already holds the mandate.

Every test uses a fresh user and an APPROVED autonomous mandate, inserted by SQL, and starts
its run with `start_user_run`. Each asserts a fresh `running` run with no events before
`execute_run`, and catches whatever escapes it, so its named assert is the first to fail.
The agents are stand-ins: one proposes an unknown kind every step (12 rejected steps, then
`completed`/`no_match`, no catalog needed), one crashes. The LLM service answers 404 to
everything; no test reaches the judge.
"""

import secrets

import httpx
import psycopg
import pytest
from conftest import T0
from psycopg import errors
from psycopg.types.json import Jsonb

from core import events, orchestrator, runs
from core.db import CONNECT_KWARGS, make_pool
from core.events import read_events

EXPIRES_AT = "2030-06-01T00:00:00Z"
SLOT = {
    "id": "slot1",
    "hard": {"category": "T-shirt", "color": ["Black"], "size": "M", "max_price": 1500, "qty": 1},
    "soft": [{"id": "s1", "text": "cotton"}],
}
STEPS = ["agent.step"] * orchestrator.MAX_STEPS


class UnknownKindAgent:
    """Proposes a kind Core doesn't know, every step."""

    def step(self, request: dict) -> dict:
        return {"kind": "nope", "rationale": "test"}


class CrashingAgent:
    """Crashes on its first step."""

    def step(self, request: dict) -> dict:
        raise RuntimeError("agent crashed")


class _FinalEventLost(RuntimeError):
    """The wrapped append_event refused to store this final event."""


@pytest.fixture
def conn(test_database_url: str):
    with psycopg.connect(test_database_url, connect_timeout=3, autocommit=True) as c:
        yield c


@pytest.fixture
def pool(test_database_url: str):
    p = make_pool(test_database_url, min_size=1)
    p.open(wait=True)
    try:
        yield p
    finally:
        p.close()


@pytest.fixture
def llm():
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(404))) as c:
        yield c


def _mandate(conn, user_id: str) -> str:
    """An APPROVED autonomous mandate, inserted by SQL."""
    intent_id = "int_t" + secrets.token_hex(8)
    conn.execute(
        "INSERT INTO mandates (intent_id, user_id, raw_request, mode, slots, max_total,"
        " seller_allowlist, expires_at, status, created_at)"
        " VALUES (%s, %s, 'black tee, size M, under $15', 'autonomous', %s, NULL, %s, %s,"
        " 'APPROVED', %s)",
        [intent_id, user_id, Jsonb([SLOT]), Jsonb(["sel_03"]), EXPIRES_AT, T0],
    )
    return intent_id


def _start(conn, fresh_user) -> tuple[str, str]:
    """A fresh mandate with a stored running run and no events: (intent_id, run_id)."""
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    run_id = orchestrator.start_user_run(conn, intent_id, user_id=user_id, now=T0)
    fresh = (runs.latest_run(conn, intent_id)["state"], read_events(conn, intent_id))
    assert fresh == ("running", []), "the test mandate does not start fresh"
    return intent_id, run_id


def _losing(monkeypatch, name: str) -> None:
    """append_event raises _FinalEventLost for `name` and stores every other event."""
    real = events.append_event

    def append_event(conn, intent_id, run_id, event, data, *, at):
        if event == name:
            raise _FinalEventLost(name)
        return real(conn, intent_id, run_id, event, data, at=at)

    monkeypatch.setattr(events, "append_event", append_event)


def _probe(url: str, intent_id: str) -> str:
    """Try to lock the mandate FOR UPDATE NOWAIT on another connection: `refused` while
    another transaction holds it, else `granted` (and released at once). Never waits."""
    with psycopg.connect(url, **CONNECT_KWARGS) as other:
        try:
            with other.transaction():
                other.execute(
                    "SELECT 1 FROM mandates WHERE intent_id = %s FOR UPDATE NOWAIT", [intent_id]
                )
        except errors.LockNotAvailable:
            return "refused"
    return "granted"


def _probing(monkeypatch, url: str, intent_id: str, name: str) -> list[str]:
    """runs.<name> probes the mandate before it ends the run; returns the probes' results."""
    probes: list[str] = []
    real = getattr(runs, name)

    def end(*args, **kwargs):
        probes.append(_probe(url, intent_id))
        return real(*args, **kwargs)

    monkeypatch.setattr(runs, name, end)
    return probes


def _execute(pool, run_id: str, agent, llm, clock) -> Exception | None:
    """execute_run, returning what escaped it (None when nothing did)."""
    try:
        orchestrator.execute_run(pool, run_id, agent=agent, llm=llm, clock=clock)
    except Exception as e:
        return e
    return None


def _names(conn, intent_id: str) -> list[str]:
    return [e["event"] for e in read_events(conn, intent_id)]


def test_lost_completed_event_fails_the_run(conn, pool, llm, clock, fresh_user, monkeypatch):
    intent_id, run_id = _start(conn, fresh_user)
    _losing(monkeypatch, events.RUN_COMPLETED)
    escaped = _execute(pool, run_id, UnknownKindAgent(), llm, clock)
    latest = runs.latest_run(conn, intent_id)
    names = _names(conn, intent_id)
    assert (latest["state"], latest["reason"]) == ("failed", "internal_error"), (
        "a lost run.completed left the run ended without it"
    )
    assert names == ["run.started", *STEPS, "run.failed"]
    assert escaped is None, "the crash handler did not record the failure"


def test_lost_failed_event_leaves_the_run_running(conn, pool, llm, clock, fresh_user, monkeypatch):
    intent_id, run_id = _start(conn, fresh_user)
    _losing(monkeypatch, events.RUN_FAILED)
    escaped = _execute(pool, run_id, CrashingAgent(), llm, clock)
    latest = runs.latest_run(conn, intent_id)
    names = _names(conn, intent_id)
    assert (latest["state"], names) == ("running", ["run.started"]), (
        "a lost run.failed left the run ended without it"
    )
    assert isinstance(escaped, _FinalEventLost), "the lost event's error did not propagate"


def test_run_end_locks_the_mandate_first(
    conn, pool, llm, clock, fresh_user, monkeypatch, test_database_url
):
    intent_id, run_id = _start(conn, fresh_user)
    probes = _probing(monkeypatch, test_database_url, intent_id, "complete_run")
    escaped = _execute(pool, run_id, UnknownKindAgent(), llm, clock)
    latest = runs.latest_run(conn, intent_id)
    names = _names(conn, intent_id)
    assert probes == ["refused"], "the mandate was not locked before the run ended"
    ended = (latest["state"], latest["outcome"], names[-1])
    assert ended == ("completed", "no_match", "run.completed")
    assert escaped is None


def test_run_failure_locks_the_mandate_first(
    conn, pool, llm, clock, fresh_user, monkeypatch, test_database_url
):
    intent_id, run_id = _start(conn, fresh_user)
    probes = _probing(monkeypatch, test_database_url, intent_id, "fail_run")
    escaped = _execute(pool, run_id, CrashingAgent(), llm, clock)
    latest = runs.latest_run(conn, intent_id)
    names = _names(conn, intent_id)
    assert probes == ["refused"], "the mandate was not locked before the run failed"
    ended = (latest["state"], latest["reason"], names[-1])
    assert ended == ("failed", "internal_error", "run.failed")
    assert escaped is None
