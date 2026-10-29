"""The events stream, `GET /intents/{id}/events` (D15, D37, D38, D39, contracts §5 "Events
stream", C22, C29).

Every test talks to a real uvicorn server on 127.0.0.1, never Starlette's TestClient, which
buffers the whole body and would hang on an open stream. Nothing can hang: every request
has a read timeout, every stream is read inside a `with`, and every read has a deadline of
at most 10 s. A stream counts as ended only when its body finished; a body the server broke
off fails the test. Runs that a test needs before it connects, and their events, are
inserted by SQL; a test that needs a run executed posts `/run` to the live server.
"""

import json
import secrets
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from typing import NamedTuple

import httpx
import psycopg
import pytest
import uvicorn
from conftest import T0, Clock
from fastapi import FastAPI
from psycopg.types.json import Jsonb
from test_run_skeleton import CrashingAgent, FakeJudge, _mandate, scene  # noqa: F401

from core.agent import ScriptedAgent
from core.app import create_app
from core.events import read_events

TIMEOUT = httpx.Timeout(5.0, read=1.0)
SCENE_EVENTS = ["run.started", "agent.step", "agent.step", "check.done", "run.completed"]
PAST_EXPIRY = datetime(2030, 7, 1, tzinfo=UTC)


class Live(NamedTuple):
    base_url: str
    clock: Clock
    app: FastAPI


class GatedAgent:
    """Blocks its first step until `gate` is set (10 s, then raises); then ScriptedAgent."""

    def __init__(self) -> None:
        self.gate = threading.Event()

    def step(self, request: dict) -> dict:
        if not self.gate.wait(10):
            raise RuntimeError("the gate was never released")
        return ScriptedAgent().step(request)


class SSE:
    """One open stream's response, parsed as it is read.

    `events` holds `{"id", "event", "data", "lines"}`; `items` holds every event and
    keep-alive in arrival order. A read timeout means the stream is open and silent, so
    later reads return at once; only a finished body sets `ended`.
    """

    def __init__(self, response: httpx.Response) -> None:
        self.response = response
        self.status = response.status_code
        self.events: list[dict] = []
        self.items: list[tuple[str, dict | None]] = []
        self.ended = False
        self._silent = False
        self._block: list[str] = []
        self._lines = response.iter_lines()

    def read(self, seconds: float, until: Callable[["SSE"], bool] | None = None) -> "SSE":
        deadline = time.monotonic() + min(seconds, 10)
        while not self.ended and not self._silent:
            if until is not None and until(self):
                break
            if time.monotonic() >= deadline:
                break
            try:
                line = next(self._lines)
            except StopIteration:
                self.ended = True
            except httpx.ReadTimeout:
                self._silent = True
            except httpx.RemoteProtocolError as e:
                pytest.fail(f"the stream broke instead of closing: {e}")
            else:
                self._take(line)
        return self

    def body(self) -> object:
        return json.loads(self.response.read())

    def ids(self) -> list[int]:
        return [e["id"] for e in self.events]

    def keepalives(self) -> int:
        return sum(1 for kind, _ in self.items if kind == "keep-alive")

    def _take(self, line: str) -> None:
        if line.startswith(":"):
            if line == ": keep-alive":
                self.items.append(("keep-alive", None))
            return
        if line:
            self._block.append(line)
            return
        if not self._block:
            return
        lines, self._block = self._block, []
        fields = dict(line.split(": ", 1) for line in lines)
        event = {
            "id": int(fields["id"]),
            "event": fields["event"],
            "data": json.loads(fields["data"]),
            "lines": lines,
        }
        self.events.append(event)
        self.items.append(("event", event))


def _has(name: str) -> Callable[[SSE], bool]:
    return lambda s: any(e["event"] == name for e in s.events)


def _keepalive_after(name: str) -> Callable[[SSE], bool]:
    """True once an event `name` arrived and a keep-alive came after it."""

    def check(s: SSE) -> bool:
        seen = False
        for kind, event in s.items:
            seen = seen or (kind == "event" and event["event"] == name)
            if seen and kind == "keep-alive":
                return True
        return False

    return check


def _increasing(ids: list[int]) -> bool:
    return all(a < b for a, b in zip(ids, ids[1:], strict=False))


@pytest.fixture
def conn(test_database_url: str):
    with psycopg.connect(test_database_url, connect_timeout=3, autocommit=True) as c:
        yield c


@pytest.fixture
def judge() -> FakeJudge:
    return FakeJudge()


@pytest.fixture
def live_api(test_database_url: str, judge: FakeJudge):
    """A function that starts the app on a live uvicorn server with the given agent."""
    started: list[tuple[uvicorn.Server, threading.Thread, socket.socket]] = []

    def _start(agent=None) -> Live:
        clock = Clock()
        app = create_app(
            test_database_url,
            llm_transport=httpx.MockTransport(judge.handle),
            clock=clock,
            agent=agent or ScriptedAgent(),
            events_poll_s=0.1,
            events_keepalive_s=0.3,
        )
        server = uvicorn.Server(
            uvicorn.Config(app, lifespan="on", timeout_graceful_shutdown=2, log_level="warning")
        )
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        started.append((server, thread, sock))
        deadline = time.monotonic() + 10
        while not server.started:
            if not thread.is_alive() or time.monotonic() >= deadline:
                pytest.fail("the live server did not start within 10 s")
            time.sleep(0.01)
        return Live(f"http://127.0.0.1:{sock.getsockname()[1]}", clock, app)

    yield _start
    for server, _, _ in started:
        server.should_exit = True
    stuck = []
    for _, thread, sock in started:
        thread.join(10)
        if thread.is_alive():
            stuck.append(sock.getsockname())
        sock.close()
    if stuck:
        pytest.fail(f"a live server did not stop within 10 s: {stuck}")


@contextmanager
def _stream(
    live: Live, intent_id: str, user_id: str | None, last_event_id: str | None = None
) -> Iterator[SSE]:
    headers = {}
    if user_id is not None:
        headers["X-Demo-User"] = user_id
    if last_event_id is not None:
        headers["Last-Event-ID"] = last_event_id
    url = f"{live.base_url}/intents/{intent_id}/events"
    with (
        httpx.Client(timeout=TIMEOUT) as client,
        client.stream("GET", url, headers=headers) as response,
    ):
        yield SSE(response)


def _run(live: Live, user_id: str, intent_id: str, timeout=TIMEOUT) -> httpx.Response:
    url = f"{live.base_url}/intents/{intent_id}/run"
    return httpx.post(url, headers={"X-Demo-User": user_id}, timeout=timeout)


def _start_run(live: Live, user_id: str, intent_id: str) -> str:
    r = _run(live, user_id, intent_id)
    assert r.status_code == 202, r.text
    return r.json()["run_id"]


def _wait_run(live: Live, user_id: str, intent_id: str) -> dict:
    """The latest run once it is no longer running (deadline 10 s)."""
    url = f"{live.base_url}/intents/{intent_id}"
    deadline = time.monotonic() + 10
    while True:
        r = httpx.get(url, headers={"X-Demo-User": user_id}, timeout=TIMEOUT)
        assert r.status_code == 200, r.text
        run = r.json()["latest_run"]
        if run is not None and run["state"] != "running":
            return run
        assert time.monotonic() < deadline, "the run did not end within 10 s"
        time.sleep(0.05)


def _event_ids(conn, intent_id: str) -> list[int]:
    """Every stored event of the mandate, in id order."""
    rows = conn.execute(
        "SELECT event_id FROM run_events WHERE intent_id = %s ORDER BY event_id", [intent_id]
    )
    return [row[0] for row in rows.fetchall()]


def _fresh(conn, intent_id: str) -> None:
    count = conn.execute("SELECT count(*) FROM runs WHERE intent_id = %s", [intent_id])
    assert (count.fetchone()[0], _event_ids(conn, intent_id)) == (0, []), (
        "the mandate already has a run or events"
    )


def _seed_run(
    conn, intent_id: str, state: str = "completed", outcome: str | None = None, reason=None
) -> str:
    run_id = "run_t" + secrets.token_hex(8)
    ended_at = None if state == "running" else T0
    conn.execute(
        "INSERT INTO runs (run_id, intent_id, trigger, state, outcome, reason, started_at,"
        " ended_at) VALUES (%s, %s, 'user', %s, %s, %s, %s, %s)",
        [run_id, intent_id, state, outcome, reason, T0, ended_at],
    )
    return run_id


def _seed_event(conn, intent_id: str, run_id: str, event: str, event_id: int | None = None) -> int:
    data = Jsonb({"run_id": run_id, "seeded": event})
    if event_id is None:
        row = conn.execute(
            "INSERT INTO run_events (intent_id, run_id, event, data, at)"
            " VALUES (%s, %s, %s, %s, %s) RETURNING event_id",
            [intent_id, run_id, event, data, T0],
        )
        return row.fetchone()[0]
    conn.execute(
        "INSERT INTO run_events (event_id, intent_id, run_id, event, data, at)"
        " OVERRIDING SYSTEM VALUE VALUES (%s, %s, %s, %s, %s, %s)",
        [event_id, intent_id, run_id, event, data, T0],
    )
    return event_id


def _watching_mandate(conn, user_id: str) -> tuple[str, list[int]]:
    """An APPROVED mandate whose one run ended `blocked`: (intent_id, its two event ids)."""
    intent_id = _mandate(conn, user_id)
    _fresh(conn, intent_id)
    run_id = _seed_run(conn, intent_id, outcome="blocked")
    ids = [_seed_event(conn, intent_id, run_id, name) for name in ["run.started", "run.completed"]]
    return intent_id, ids


def _two_run_mandate(conn, user_id: str) -> tuple[str, list[int]]:
    """A watching mandate with an earlier `no_match` run (f1, f2) and a later `blocked` run
    (f3, f4): (intent_id, [f1, f2, f3, f4])."""
    intent_id = _mandate(conn, user_id)
    _fresh(conn, intent_id)
    ids = []
    for outcome in ["no_match", "blocked"]:
        run_id = _seed_run(conn, intent_id, outcome=outcome)
        ids += [_seed_event(conn, intent_id, run_id, n) for n in ["run.started", "run.completed"]]
    assert _event_ids(conn, intent_id) == ids, "the seeded mandate has other events"
    return intent_id, ids


def _stored(conn, intent_id: str) -> list[tuple]:
    return [(e["id"], e["event"], e["data"]) for e in read_events(conn, intent_id)]


def _received(s: SSE) -> list[tuple]:
    return [(e["id"], e["event"], e["data"]) for e in s.events]


# Replay and live delivery


@pytest.mark.usefixtures("scene")
def test_events_scene2_end_to_end(live_api, conn, fresh_user):
    live = live_api()
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    _fresh(conn, intent_id)
    run_id = _start_run(live, user_id, intent_id)

    with _stream(live, intent_id, user_id) as s:
        s.read(10, until=_has("run.completed"))

    headers = s.response.headers
    assert (
        s.status,
        headers.get("content-type", "").startswith("text/event-stream"),
        headers.get("cache-control"),
    ) == (200, True, "no-cache"), "the stream's status or headers are wrong"
    assert [e["event"] for e in s.events] == SCENE_EVENTS, "the stream's events are not scene 2's"
    shapes = [[line.split(":", 1)[0] for line in e["lines"]] for e in s.events]
    assert all(sorted(shape) == ["data", "event", "id"] for shape in shapes), (
        "an event block does not have exactly one id, event and data line"
    )
    assert _increasing(s.ids()), "event ids do not increase"
    assert _received(s) == _stored(conn, intent_id), "the stream differs from the stored events"
    assert {e["data"]["run_id"] for e in s.events} == {run_id}, "an event is not /run's run"
    assert s.events[-1]["data"]["outcome"] == "blocked", "run.completed is not blocked"


@pytest.mark.usefixtures("scene")
def test_events_replay_on_connect(live_api, conn, fresh_user):
    live = live_api()
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    _fresh(conn, intent_id)
    _start_run(live, user_id, intent_id)
    assert _wait_run(live, user_id, intent_id)["state"] == "completed"

    with _stream(live, intent_id, user_id) as s:
        s.read(10, until=_has("run.completed"))

    assert [e["event"] for e in s.events] == SCENE_EVENTS, "replay is not the five stored events"
    assert _received(s) == _stored(conn, intent_id), "replay differs from the stored events"


def test_events_replay_is_the_latest_run(live_api, conn, fresh_user):
    live = live_api()
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    _fresh(conn, intent_id)
    earlier = _seed_run(conn, intent_id, outcome="no_match")
    old = [_seed_event(conn, intent_id, earlier, n) for n in ["run.started", "run.completed"]]
    later = _seed_run(conn, intent_id, state="running")
    assert _event_ids(conn, intent_id) == old, "the seeded mandate has other events"

    with _stream(live, intent_id, user_id) as s:
        s.read(1)
        started = _seed_event(conn, intent_id, later, "run.started")
        s.read(5, until=lambda s: started in s.ids())

    assert s.ids() == [started], "the stream sent an earlier run's events"


@pytest.mark.usefixtures("scene")
def test_events_deliver_new_events_live(live_api, conn, fresh_user):
    agent = GatedAgent()
    live = live_api(agent)
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    _fresh(conn, intent_id)
    _start_run(live, user_id, intent_id)

    with _stream(live, intent_id, user_id) as s:
        s.read(10, until=_has("run.started"))
        before = len(s.events)
        agent.gate.set()
        s.read(10, until=_has("run.completed"))

    assert _increasing(s.ids()), "the stream sent an event twice"
    assert _received(s) == _stored(conn, intent_id), "the stream differs from the stored events"
    assert len(s.events) > before, "no event arrived after the gate was released"


# Resume


@pytest.mark.usefixtures("scene")
def test_events_resume_after_last_event_id(live_api, conn, fresh_user):
    live = live_api()
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    _fresh(conn, intent_id)
    _start_run(live, user_id, intent_id)
    _wait_run(live, user_id, intent_id)
    e1, e2, e3, e4, e5 = [e["id"] for e in read_events(conn, intent_id)]

    with _stream(live, intent_id, user_id, last_event_id=str(e2)) as s:
        s.read(1)

    assert all(i > e2 for i in s.ids()), "resume re-sent an event at or before Last-Event-ID"
    assert s.ids() == [e3, e4, e5], "resume did not send exactly the events after Last-Event-ID"


def test_events_resume_spans_runs(live_api, conn, fresh_user):
    live = live_api()
    user_id = fresh_user()
    intent_id, (f1, f2, f3, f4) = _two_run_mandate(conn, user_id)

    with _stream(live, intent_id, user_id, last_event_id=str(f1)) as s:
        s.read(1)

    assert s.ids() == [f2, f3, f4], "resume left out events after Last-Event-ID"


def test_events_bad_last_event_id_replays_latest_run(live_api, conn, fresh_user):
    live = live_api()
    user_id = fresh_user()
    intent_id, (f1, f2, f3, f4) = _two_run_mandate(conn, user_id)

    for bad in ["abc", "-1", "1.5", "+3", "3_0", "1" * 25]:
        with _stream(live, intent_id, user_id, last_event_id=bad) as s:
            s.read(1)

        assert s.status == 200, "a Last-Event-ID that is not a decimal integer was not answered 200"
        assert s.ids() == [f3, f4], f"Last-Event-ID {bad!r} did not replay the latest run"


# Keep-alive and closing


def test_events_keep_alive_while_idle(live_api, conn, fresh_user):
    live = live_api()
    user_id = fresh_user()
    intent_id, (f1, f2, f3, f4) = _two_run_mandate(conn, user_id)

    with _stream(live, intent_id, user_id) as s:
        s.read(1.5)

    after = [kind for kind, _ in s.items[s.items.index(("event", s.events[-1])) + 1 :]]
    assert after.count("keep-alive") >= 2, "no keep-alive comment while idle"
    assert len(s.ids()) == len(set(s.ids())), "an event arrived twice"
    assert s.items[0][0] == "event", "a keep-alive came before the replayed events"


@pytest.mark.usefixtures("scene")
def test_events_stay_open_while_watching(live_api, conn, fresh_user):
    live = live_api()
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    _fresh(conn, intent_id)
    _start_run(live, user_id, intent_id)

    with _stream(live, intent_id, user_id) as s:
        s.read(10, until=_has("run.completed"))
        s.read(2)

    assert not s.ended, "the stream closed while the mandate was watching"
    assert _keepalive_after("run.completed")(s), "no keep-alive after run.completed while watching"


@pytest.mark.usefixtures("scene")
def test_events_close_after_run_failed(live_api, conn, fresh_user):
    live = live_api(CrashingAgent())
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    _fresh(conn, intent_id)
    _start_run(live, user_id, intent_id)

    with _stream(live, intent_id, user_id) as s:
        s.read(5)

    assert s.ended, "the stream did not close after run.failed"
    assert s.events and s.events[-1]["event"] == "run.failed", "the last event is not run.failed"


def test_events_close_waits_for_the_terminal_event(live_api, conn, fresh_user):
    live = live_api()
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    _fresh(conn, intent_id)
    run_id = _seed_run(conn, intent_id, state="failed", reason="internal_error")
    started = _seed_event(conn, intent_id, run_id, "run.started")

    with _stream(live, intent_id, user_id) as s:
        s.read(1)
        assert not s.ended, "the stream closed before the run's terminal event"
        failed = _seed_event(conn, intent_id, run_id, "run.failed")
        s.read(5)

    assert (s.ids(), s.ended) == ([started, failed], True), (
        "the stream did not deliver run.failed and then close"
    )


@pytest.mark.usefixtures("scene")
def test_events_close_when_the_watch_expires(live_api, conn, fresh_user):
    live = live_api()
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    _fresh(conn, intent_id)
    _start_run(live, user_id, intent_id)

    with _stream(live, intent_id, user_id) as s:
        s.read(10, until=_keepalive_after("run.completed"))
        assert _keepalive_after("run.completed")(s), "no keep-alive after run.completed"
        sent = len(s.events)
        live.clock.now = PAST_EXPIRY
        s.read(5)

    assert s.ended, "the stream did not close once the watch expired"
    assert len(s.events) == sent, "an event arrived after the clock moved"


def test_events_mandate_without_a_run_closes(live_api, conn, fresh_user):
    live = live_api()
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    _fresh(conn, intent_id)

    with _stream(live, intent_id, user_id) as s:
        s.read(5)

    assert s.ended, "the stream for a mandate with no run did not close"
    assert (s.status, s.events) == (200, []), "a mandate with no run was not a 200 with no event"


# Who is calling


def test_events_unknown_user_is_401(live_api, conn, fresh_user):
    live = live_api()
    intent_id, _ = _watching_mandate(conn, fresh_user())

    for user_id in [None, "usr_nobody"]:
        with _stream(live, intent_id, user_id) as s:
            assert s.status == 401, f"X-Demo-User {user_id!r} was not a 401"
            assert s.body() == {"detail": {"reasons": ["unknown_user"]}}


def test_events_other_users_mandate_is_404(live_api, conn, fresh_user):
    live = live_api()
    intent_id, _ = _watching_mandate(conn, fresh_user())
    other = fresh_user()

    with _stream(live, intent_id, other) as s:
        assert s.status == 404, "another user's mandate was not a 404"
        assert s.body() == {"detail": {"reasons": ["not_found"]}}
    with _stream(live, "int_missing", other) as s:
        assert s.status == 404, "a missing mandate was not a 404"
        assert s.body() == {"detail": {"reasons": ["not_found"]}}


# The pool


@pytest.mark.usefixtures("scene")
def test_events_streams_leave_the_pool_usable(live_api, conn, fresh_user):
    live = live_api()
    pool = live.app.state.pool
    user_id = fresh_user()
    watched = [_watching_mandate(conn, user_id)[0] for _ in range(3)]

    with ExitStack() as stack:
        streams = [stack.enter_context(_stream(live, i, user_id)) for i in watched]
        for s in streams:
            s.read(10, until=_keepalive_after("run.completed"))
        idle = []
        for _ in range(100):
            idle.append(pool.get_stats()["pool_available"])
            time.sleep(0.01)

        assert 4 in idle, "the open streams held pool connections between polls"
        fourth = _mandate(conn, user_id)
        _fresh(conn, fourth)
        r = _run(live, user_id, fourth, timeout=httpx.Timeout(10.0))
        assert r.status_code == 202, "/run did not answer 202 while three streams were open"
        run = _wait_run(live, user_id, fourth)
        assert (run["state"], run["outcome"]) == ("completed", "blocked"), "the fourth run failed"
        health = httpx.get(f"{live.base_url}/health", timeout=TIMEOUT)
        assert health.status_code == 200, "/health did not answer 200"
        for s in streams:
            before = s.keepalives()
            s.read(3, until=lambda s, n=before: s.keepalives() > n)
            assert s.keepalives() > before, "an open stream stopped sending keep-alives"


# Order


def test_events_sent_in_id_order(live_api, conn, fresh_user):
    live = live_api()
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    _fresh(conn, intent_id)
    run_id = _seed_run(conn, intent_id, outcome="blocked")
    top = conn.execute("SELECT coalesce(max(event_id), 0) FROM run_events").fetchone()[0]
    base = top + 10**9
    for offset, name in reversed(list(enumerate(SCENE_EVENTS, start=1))):
        _seed_event(conn, intent_id, run_id, name, event_id=base + offset)
    seeded = [base + offset for offset in range(1, 6)]

    with _stream(live, intent_id, user_id) as s:
        s.read(1)

    assert _increasing(s.ids()), "events arrived out of id order"
    assert s.ids() == seeded, "the stream did not send exactly the seeded events"


# Isolation


def test_events_only_the_callers_mandate(live_api, conn, fresh_user):
    live = live_api()
    user_a = fresh_user()
    intent_a, (a1, a2) = _watching_mandate(conn, user_a)
    intent_b = _mandate(conn, fresh_user())
    _fresh(conn, intent_b)
    run_b = _seed_run(conn, intent_b, state="running")
    _seed_event(conn, intent_b, run_b, "run.started")
    assert _event_ids(conn, intent_a) == [a1, a2], "A's mandate does not hold exactly a1 and a2"

    with _stream(live, intent_a, user_a) as s:
        s.read(10, until=_keepalive_after("run.completed"))
        _seed_event(conn, intent_b, run_b, "run.completed")
        s.read(1)

    assert set(s.ids()) <= {a1, a2}, "the stream sent another mandate's events"
    assert s.ids() == [a1, a2], "the stream did not send exactly A's events"
