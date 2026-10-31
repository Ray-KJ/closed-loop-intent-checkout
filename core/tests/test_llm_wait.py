"""Core waits LLM_TIMEOUT_S for the LLM service, and the chat routes hold no pool connection
while they wait (C42, Core side).

Every test runs the app on a one-connection pool, so a connection held across the LLM call
leaves none for a second request: its getconn waits the pool timeout and the route is a 500.
The fake LLM here can block inside the call until the test releases it, so a test can send
a database-only request while another request is known to be waiting on the LLM.
"""

import secrets
import threading

import httpx
import pytest
from conftest import Clock
from fastapi.testclient import TestClient

from core.app import LLM_TIMEOUT_S, create_app


class Gate:
    """The LLM service, faked: records each request and answers `status` with `body` as JSON.
    With `block` set, it sets `entered` and waits (at most 10 s) on `release` first."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200
        self.body: object = {"slots": [], "max_total": None}
        self.block = False
        self.entered = threading.Event()
        self.release = threading.Event()

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.block:
            self.entered.set()
            self.release.wait(10)
        return httpx.Response(self.status, json=self.body)


@pytest.fixture
def gate() -> Gate:
    return Gate()


@pytest.fixture
def one_conn(test_database_url: str, gate: Gate):
    """The app on a one-connection pool, with the gate as its LLM service."""
    app = create_app(
        test_database_url,
        pool_min_size=1,
        llm_transport=httpx.MockTransport(gate.handle),
        clock=Clock(),
    )
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def _as(user_id: str) -> dict:
    return {"X-Demo-User": user_id}


def _collect_slot(**hard) -> dict:
    """A valid chat slot (as in test_intents_collect.py)."""
    return {
        "id": "slot1",
        "hard": {
            "category": "Trousers",
            "color": ["Black"],
            "size": "M",
            "max_price": 6000,
            "qty": 1,
            **hard,
        },
        "soft": [],
    }


def _collect_body() -> dict:
    """A valid flat collect body."""
    return {
        "raw_request": "black trousers",
        "current": {"slots": [_collect_slot()], "max_total": None},
        "confirmed_fields": [],
        "pending_switch": False,
    }


def _collect_result() -> dict:
    """A valid collection result: one slot whose quantity is not answered yet."""
    return {
        "draft": {"slots": [_collect_slot(qty=None)], "max_total": None},
        "status": "needs_input",
        "confirmed_fields": [],
        "missing_fields": ["slot1.hard.qty"],
        "reply": "How many pairs would you like?",
    }


def _parse_result() -> dict:
    """A valid parse result: one bounded slot (as in test_intents_api.py)."""
    return {
        "slots": [
            {
                "id": "slot1",
                "hard": {
                    "category": None,
                    "color": None,
                    "size": None,
                    "max_price": 6000,
                    "qty": 1,
                },
                "soft": [],
            }
        ],
        "max_total": None,
    }


def _create_body() -> dict:
    return {"raw_request": "joggers", "mode": "autonomous"}


def _in_flight(client, gate: Gate, path: str, user_id: str, body: dict):
    """Send POST `path` in a thread with the gate blocking; returns the thread and the list
    its response lands in."""
    gate.block = True
    responses: list = []

    def call() -> None:
        responses.append(client.post(path, headers=_as(user_id), json=body))

    thread = threading.Thread(target=call)
    thread.start()
    return thread, responses


def _assert_pool_free_while_waiting(
    client, gate: Gate, path: str, body: dict, who: str, user_id: str
) -> httpx.Response:
    """Start POST `path` blocked inside the LLM call, check a GET /intents is served while it
    waits, then release it and return its response."""
    thread, responses = _in_flight(client, gate, path, user_id, body)
    try:
        assert gate.entered.wait(5), f"{who} never reached the LLM"
        r = client.get("/intents", headers=_as(user_id))
        assert r.status_code == 200, (
            f"GET /intents was not served while {who} waited on the LLM: {r.status_code} {r.text}"
        )
    finally:
        gate.release.set()
        thread.join(15)
    assert responses, f"{who} never answered after release"
    return responses[0]


def test_llm_timeout_is_50_s(one_conn, gate, fresh_user):
    gate.body = _collect_result()

    r = one_conn.post("/intents/collect", headers=_as(fresh_user()), json=_collect_body())

    assert r.status_code == 200, r.text
    assert len(gate.requests) == 1
    assert gate.requests[0].extensions["timeout"] == {
        "connect": 50,
        "read": 50,
        "write": 50,
        "pool": 50,
    }
    assert LLM_TIMEOUT_S == 50


def test_collect_in_flight_leaves_pool_free(one_conn, gate, fresh_user):
    gate.body = _collect_result()

    r = _assert_pool_free_while_waiting(
        one_conn, gate, "/intents/collect", _collect_body(), "collect", fresh_user()
    )

    assert r.status_code == 200, r.text


def test_create_in_flight_leaves_pool_free(one_conn, gate, fresh_user):
    gate.body = _parse_result()

    r = _assert_pool_free_while_waiting(
        one_conn, gate, "/intents", _create_body(), "POST /intents", fresh_user()
    )

    assert r.status_code == 201, r.text


def test_parse_in_flight_leaves_pool_free(one_conn, gate, fresh_user):
    gate.body = _parse_result()

    r = _assert_pool_free_while_waiting(
        one_conn, gate, "/intents/parse", {"raw_request": "joggers"}, "parse", fresh_user()
    )

    assert r.status_code == 200, r.text


def test_create_stores_mandate_after_llm_call(one_conn, gate, fresh_user):
    user_id = fresh_user()
    before = one_conn.get("/intents", headers=_as(user_id))
    assert before.status_code == 200, before.text
    assert before.json() == []
    gate.body = _parse_result()

    r = one_conn.post("/intents", headers=_as(user_id), json=_create_body())

    assert r.status_code == 201, r.text
    assert len(gate.requests) == 1
    after = one_conn.get("/intents", headers=_as(user_id))
    assert after.status_code == 200, after.text
    listed = after.json()
    assert len(listed) == 1, listed
    assert listed[0]["intent_id"] == r.json()["intent_id"]


def test_create_unknown_user_is_401_without_llm_call(one_conn, gate):
    gate.body = _parse_result()

    r = one_conn.post(
        "/intents", headers=_as(f"usr_nobody_{secrets.token_hex(8)}"), json=_create_body()
    )

    assert r.status_code == 401, r.text
    assert r.json() == {"detail": {"reasons": ["unknown_user"]}}
    assert gate.requests == []
