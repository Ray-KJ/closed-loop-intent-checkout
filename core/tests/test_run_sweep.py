"""Startup fails the runs a Core restart cut off (runs.fail_interrupted, app lifespan; C27,
C38, contracts §4 "Runs and watching", §5 "Events stream").

A run executes in a background task of the Core process, so a reload or crash leaves its row
`running` for good. At startup, before serving, the app fails every running run as
`internal_error`, each in its own transaction: the mandate locked `FOR KEY SHARE` first, then
the run's end, then its `run.failed`, so a run read as failed always has the event.

Every test on the shared test database uses a fresh user and APPROVED autonomous mandates,
inserted by SQL, and inserts its runs by SQL (ended ones shaped to fit `runs_shape`). A
cut-off run is a running run with a `run.started` and one `agent.step`, appended with
`events.append_event`, as if the process died mid-way. Five tests start the app (clock at
T1, a stand-in agent that proposes an unknown kind every step, an LLM service answering 404)
and keep whatever escapes its startup; three call the sweep directly and keep what escapes
it, so each named assert is the first to fail. Two of them wrap `events.append_event` or
`runs.fail_run` for the test's own run only: the shared test database may hold running runs
earlier tests left behind, swept first, and those must not reach the wrapper. Assertions look
only at the test's own mandates and runs.

The three tests on a database that is not fully migrated run on the scratch database
(`scratch_database_url`, empty and recreated before every test), never the shared one: two on
it as created, with no tables, and one migrated with `testdb.migrate` and then `run_events`
dropped, with its own user, mandate and cut-off run.
"""

import logging
import secrets
from datetime import timedelta

import httpx
import psycopg
import pytest
from conftest import T0, Clock
from fastapi.testclient import TestClient
from psycopg import errors
from psycopg.types.json import Jsonb

from core import events, runs, testdb
from core.app import create_app
from core.db import CONNECT_KWARGS
from core.events import read_events
from core.mandates import _format_time

T1 = T0 + timedelta(days=1)
EXPIRES_AT = "2030-06-01T00:00:00Z"
SLOT = {
    "id": "slot1",
    "hard": {"category": "T-shirt", "color": ["Black"], "size": "M", "max_price": 1500, "qty": 1},
    "soft": [{"id": "s1", "text": "cotton"}],
}
FINAL_EVENT = {"completed": events.RUN_COMPLETED, "failed": events.RUN_FAILED}


class UnknownKindAgent:
    """Proposes a kind Core doesn't know, every step."""

    def step(self, request: dict) -> dict:
        return {"kind": "nope", "rationale": "test"}


class _EventLost(RuntimeError):
    """The wrapped append_event refused to store this run's run.failed."""


@pytest.fixture
def conn(test_database_url: str):
    with psycopg.connect(test_database_url, connect_timeout=3, autocommit=True) as c:
        yield c


@pytest.fixture
def scratch_conn(scratch_database_url: str):
    """An autocommit connection to this test's scratch database."""
    with psycopg.connect(scratch_database_url, connect_timeout=3, autocommit=True) as c:
        yield c


@pytest.fixture
def start_app(test_database_url: str):
    """A function that starts the app and returns (client, what escaped its startup)."""
    clients: list[TestClient] = []

    def _start_app(url: str | None = None) -> tuple[TestClient | None, Exception | None]:
        app = create_app(
            url or test_database_url,
            llm_transport=httpx.MockTransport(lambda request: httpx.Response(404)),
            clock=Clock(T1),
            agent=UnknownKindAgent(),
        )
        client = TestClient(app, raise_server_exceptions=False)
        try:
            client.__enter__()
        except Exception as e:
            return None, e
        clients.append(client)
        return client, None

    yield _start_app
    for client in clients:
        client.__exit__(None, None, None)


def _user(conn) -> str:
    """A new user `usr_t<16 hex>`, inserted on this connection (fresh_user writes only to the
    shared test database)."""
    user_id = "usr_t" + secrets.token_hex(8)
    conn.execute("INSERT INTO users (user_id, name) VALUES (%s, 'Test User')", [user_id])
    return user_id


def _regclass(conn, name: str) -> str | None:
    """to_regclass(name): the relation's name, or None when there is no such relation."""
    return conn.execute("SELECT to_regclass(%s)::text", [name]).fetchone()[0]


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


def _append(conn, intent_id: str, run_id: str, event: str) -> None:
    events.append_event(conn, intent_id, run_id, event, {"run_id": run_id}, at=T0)


def _cut_off(conn, intent_id: str) -> str:
    """A running run with a run.started and one agent.step, as a dead process left it."""
    run_id = "run_t" + secrets.token_hex(8)
    conn.execute(
        "INSERT INTO runs (run_id, intent_id, trigger, state, started_at)"
        " VALUES (%s, %s, 'user', 'running', %s)",
        [run_id, intent_id, T0],
    )
    _append(conn, intent_id, run_id, events.RUN_STARTED)
    _append(conn, intent_id, run_id, events.AGENT_STEP)
    return run_id


def _ended(conn, intent_id: str, state: str, outcome: str | None, reason: str | None) -> str:
    """An ended run with a run.started and its final event."""
    run_id = "run_t" + secrets.token_hex(8)
    conn.execute(
        "INSERT INTO runs (run_id, intent_id, trigger, state, outcome, reason, started_at,"
        " ended_at) VALUES (%s, %s, 'user', %s, %s, %s, %s, %s)",
        [run_id, intent_id, state, outcome, reason, T0, T0],
    )
    _append(conn, intent_id, run_id, events.RUN_STARTED)
    _append(conn, intent_id, run_id, FINAL_EVENT[state])
    return run_id


def _row(conn, run_id: str) -> tuple:
    """(run_id, state, outcome, reason, ended_at) of the run."""
    return conn.execute(
        "SELECT run_id, state, outcome, reason, ended_at FROM runs WHERE run_id = %s", [run_id]
    ).fetchone()


def _state(conn, run_id: str) -> str:
    return _row(conn, run_id)[1]


def _events(conn, intent_ids: list[str]) -> list[tuple]:
    """(event_id, run_id, event) of every event of these mandates, by id."""
    return conn.execute(
        "SELECT event_id, run_id, event FROM run_events WHERE intent_id = ANY(%s)"
        " ORDER BY event_id",
        [intent_ids],
    ).fetchall()


def _run_events(conn, run_id: str) -> list[tuple]:
    """(event, data) of the run's events, by id."""
    return conn.execute(
        "SELECT event, data FROM run_events WHERE run_id = %s ORDER BY event_id", [run_id]
    ).fetchall()


def _sweep(conn) -> Exception | None:
    """runs.fail_interrupted at T1, returning what escaped it (None when nothing did)."""
    try:
        runs.fail_interrupted(conn, now=T1)
    except Exception as e:
        return e
    return None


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


def test_startup_fails_a_running_run(conn, start_app, fresh_user):
    user_id = fresh_user()
    first, second = _mandate(conn, user_id), _mandate(conn, user_id)
    run_ids = [_cut_off(conn, first), _cut_off(conn, second)]

    _client, error = start_app()

    states = [_state(conn, run_id) for run_id in run_ids]
    assert (error, states) == (None, ["failed", "failed"]), (
        "a run left running is still running after startup"
    )
    for run_id in run_ids:
        assert _row(conn, run_id)[2:] == (None, "internal_error", T1)
        run_events = _run_events(conn, run_id)
        assert run_events[-1] == (
            events.RUN_FAILED,
            {"run_id": run_id, "reason": "internal_error", "at": _format_time(T1)},
        )
        assert [name for name, _ in run_events].count(events.RUN_FAILED) == 1


def test_run_after_startup_is_not_refused(conn, start_app, fresh_user):
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    old_run_id = _cut_off(conn, intent_id)

    client, error = start_app()
    status = None
    response = None
    if client is not None:
        response = client.post(f"/intents/{intent_id}/run", headers={"X-Demo-User": user_id})
        status = response.status_code

    assert (error, status) == (None, 202), "the next /run was refused with run_in_progress"
    new_run_id = response.json()["run_id"]
    assert new_run_id != old_run_id
    latest = runs.latest_run(conn, intent_id)
    assert (latest["run_id"], latest["state"], latest["outcome"]) == (
        new_run_id,
        "completed",
        "no_match",
    )


def test_startup_leaves_ended_runs_alone(conn, start_app, fresh_user):
    user_id = fresh_user()
    a, b = _mandate(conn, user_id), _mandate(conn, user_id)
    ended = [
        _ended(conn, a, "completed", "no_match", None),
        _ended(conn, a, "failed", None, "llm_unavailable"),
        _ended(conn, b, "completed", "stopped", "revoked"),
    ]
    swept_id = _cut_off(conn, b)
    rows_before = [_row(conn, run_id) for run_id in ended]
    events_before = _events(conn, [a, b])

    _client, error = start_app()

    assert error is None, "startup refused with ended runs present"
    assert _state(conn, swept_id) == "failed", "the running run behind ended ones was not failed"
    rows_after = [_row(conn, run_id) for run_id in ended]
    events_after = _events(conn, [a, b])
    gained = [(run_id, name) for _, run_id, name in events_after[len(events_before) :]]
    touched = (rows_after, events_after[: len(events_before)], gained)
    assert touched == (rows_before, events_before, [(swept_id, events.RUN_FAILED)]), (
        "an ended run was touched"
    )


def test_sweep_lost_event_leaves_the_run_running(conn, fresh_user, monkeypatch):
    intent_id = _mandate(conn, fresh_user())
    run_id = _cut_off(conn, intent_id)
    real = events.append_event

    def append_event(conn, intent_id, run_id_, event, data, *, at):
        if event == events.RUN_FAILED and run_id_ == run_id:
            raise _EventLost(run_id_)
        return real(conn, intent_id, run_id_, event, data, at=at)

    monkeypatch.setattr(events, "append_event", append_event)
    escaped = _sweep(conn)

    names = [name for name, _ in _run_events(conn, run_id)]
    assert (_state(conn, run_id), names.count(events.RUN_FAILED)) == ("running", 0), (
        "the run ended without its run.failed"
    )
    assert isinstance(escaped, _EventLost), "the lost event's error did not propagate"
    assert read_events(conn, intent_id)[-1]["event"] == events.AGENT_STEP


def test_sweep_locks_the_mandate_first(conn, fresh_user, monkeypatch, test_database_url):
    intent_id = _mandate(conn, fresh_user())
    run_id = _cut_off(conn, intent_id)
    probes: list[str] = []
    real = runs.fail_run

    def fail_run(conn, run_id_, *, reason, now):
        if run_id_ == run_id:
            probes.append(_probe(test_database_url, intent_id))
        return real(conn, run_id_, reason=reason, now=now)

    monkeypatch.setattr(runs, "fail_run", fail_run)
    escaped = _sweep(conn)

    assert probes == ["refused"], "the mandate was not locked before the run's end"
    assert _row(conn, run_id)[1:4] == ("failed", None, "internal_error")
    assert escaped is None


def test_startup_without_runs_table_skips_sweep(
    scratch_database_url, scratch_conn, start_app, caplog
):
    caplog.set_level(logging.WARNING, logger="core.app")
    assert _regclass(scratch_conn, "runs") is None, "scratch database already has a runs table"

    client, error = start_app(scratch_database_url)

    assert error is None, "startup failed on a database with no runs table"
    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.name == "core.app" and record.levelno == logging.WARNING
    ]
    assert warnings == ["no runs table at startup (database not migrated): sweep skipped"]
    response = client.get("/health")
    assert (response.status_code, response.json()) == (
        200,
        {"status": "ok", "database": "reachable"},
    )


def test_sweep_without_runs_table_is_reported(scratch_conn):
    assert _regclass(scratch_conn, "runs") is None, "scratch database already has a runs table"

    escaped = _sweep(scratch_conn)

    assert isinstance(escaped, runs.RunsTableMissing), (
        "the sweep did not report the missing runs table"
    )


def test_startup_stops_on_another_missing_table(scratch_database_url, scratch_conn, start_app):
    testdb.migrate(scratch_database_url)
    intent_id = _mandate(scratch_conn, _user(scratch_conn))
    run_id = _cut_off(scratch_conn, intent_id)
    scratch_conn.execute("DROP TABLE run_events CASCADE")
    shape = (_regclass(scratch_conn, "runs") is not None, _regclass(scratch_conn, "run_events"))
    assert shape == (True, None), "the scratch database is not shaped as the test needs"

    _client, error = start_app(scratch_database_url)

    assert isinstance(error, psycopg.errors.UndefinedTable), (
        "startup went on past a missing run_events table"
    )
    assert _state(scratch_conn, run_id) == "running"
