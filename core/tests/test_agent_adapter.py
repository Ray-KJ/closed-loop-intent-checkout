"""The agent adapter: Core's runs call the LLM service's `/agent/step` over HTTP, and an
agent that cannot answer fails the run as `llm_unavailable` (D6, contracts §4 "Runs and
watching", §5 "Core <-> LLM service").

Tests 1-7 call LLMAgent on a client with a mock transport and need no database. The rest
start the app with no `agent`, so it uses LLMAgent on its own client, below which a stand-in
LLM service answers. The stand-in answers `/agent/step` from ScriptedAgent, with the
service's 503, or by raising an httpx error, settable per call; `/judge` answers rows that
each name a `model`, or a 503; any other path is a 404.

Every database test uses a fresh user and an APPROVED tee mandate at `sel_03`, inserted by
SQL; the catalog is re-seeded for each test. The TestClient waits for the run's background
task, so each test reads the end state after the `/run` response, and reads it before its
first assert.
"""

import json
import secrets

import httpx
import psycopg
import pytest
from conftest import T0, Clock
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from core.agent import ScriptedAgent
from core.app import create_app
from core.events import read_events
from core.llm import LLMAgent, LLMUnavailable

TEE_PRODUCT = "prd_0386859"
TEE_VARIANT = "var_0386859006_M"
TEE_DESC = "T-shirt in premium cotton jersey."
EXPIRES_AT = "2030-06-01T00:00:00Z"
SLOT = {
    "id": "slot1",
    "hard": {"category": "T-shirt", "color": ["Black"], "size": "M", "max_price": 1500, "qty": 1},
    "soft": [{"id": "s1", "text": "cotton"}],
}
S1_PASS = {
    "constraint_id": "s1",
    "result": "pass",
    "quote": "cotton",
    "source_field": "detail_desc",
    "model": "judge-test",
}
SERVICE_503 = {"detail": {"reasons": ["llm_unavailable"]}}
SCRIPTED = "scripted"
UNAVAILABLE = "unavailable"


def _agent(answer) -> tuple[LLMAgent, list[httpx.Request]]:
    """LLMAgent on a mock transport that records each request and answers `answer`: a
    response, or an httpx error to raise."""
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    client = httpx.Client(base_url="http://llm.test", transport=httpx.MockTransport(handle))
    return LLMAgent(client), requests


class StandInService:
    """The LLM service: records each request. `/agent/step` call n answers
    `step_answers.get(n, step_default)`: SCRIPTED, UNAVAILABLE, or an httpx error to raise.
    `/judge` answers `rows`, or 503 when `judge_status` is 503."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.step_answers: dict = {}
        self.step_default = SCRIPTED
        self.judge_status = 200
        self.rows: list[dict] = [S1_PASS]
        self.steps = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/agent/step":
            self.steps += 1
            answer = self.step_answers.get(self.steps, self.step_default)
            if isinstance(answer, Exception):
                raise answer
            if answer == UNAVAILABLE:
                return httpx.Response(503, json=SERVICE_503)
            return httpx.Response(200, json=ScriptedAgent().step(json.loads(request.content)))
        if request.url.path == "/judge":
            if self.judge_status != 200:
                return httpx.Response(self.judge_status, json=SERVICE_503)
            return httpx.Response(200, json=self.rows)
        return httpx.Response(404, json={"detail": "not found"})


@pytest.fixture
def conn(test_database_url: str):
    with psycopg.connect(test_database_url, connect_timeout=3, autocommit=True) as c:
        yield c


@pytest.fixture
def catalog(conn):
    """One black size-M tee at `sel_03`, alone in the catalog."""
    conn.execute("TRUNCATE sellers, products, variants")
    conn.execute("INSERT INTO sellers (seller_id, name) VALUES ('sel_03', 'Seller 03')")
    conn.execute(
        "INSERT INTO products (product_id, prod_name, category, index_group, detail_desc,"
        " seller_id) VALUES (%s, 'R-neck Allington', 'T-shirt', 'Menswear', %s, 'sel_03')",
        [TEE_PRODUCT, TEE_DESC],
    )
    conn.execute(
        "INSERT INTO variants (variant_id, product_id, color, size, price, stock)"
        " VALUES (%s, %s, 'Black', 'M', 1299, 5)",
        [TEE_VARIANT, TEE_PRODUCT],
    )


@pytest.fixture
def service() -> StandInService:
    return StandInService()


@pytest.fixture
def make_api(test_database_url: str, service: StandInService):
    """A function that starts the app with no `agent`, on the stand-in service."""
    clients: list[TestClient] = []

    def _make_api() -> TestClient:
        app = create_app(
            test_database_url,
            llm_transport=httpx.MockTransport(service.handle),
            clock=Clock(),
        )
        client = TestClient(app, raise_server_exceptions=False)
        client.__enter__()
        clients.append(client)
        return client

    yield _make_api
    for client in clients:
        client.__exit__(None, None, None)


def _mandate(conn, user_id: str, *, mode: str = "autonomous") -> str:
    """An APPROVED tee mandate, inserted by SQL."""
    intent_id = "int_t" + secrets.token_hex(8)
    conn.execute(
        "INSERT INTO mandates (intent_id, user_id, raw_request, mode, slots, max_total,"
        " seller_allowlist, expires_at, status, created_at)"
        " VALUES (%s, %s, 'black tee, size M, under $15', %s, %s, NULL, %s, %s, 'APPROVED', %s)",
        [intent_id, user_id, mode, Jsonb([SLOT]), Jsonb(["sel_03"]), EXPIRES_AT, T0],
    )
    return intent_id


def _as(user_id: str) -> dict:
    return {"X-Demo-User": user_id}


def _detail(api, user_id: str, intent_id: str) -> dict:
    r = api.get(f"/intents/{intent_id}", headers=_as(user_id))
    assert r.status_code == 200, r.text
    return r.json()


def _run(api, user_id: str, intent_id: str) -> None:
    r = api.post(f"/intents/{intent_id}/run", headers=_as(user_id))
    assert r.status_code == 202, r.text


def _ended(detail: dict) -> tuple:
    run = detail["latest_run"] or {}
    return (run.get("state"), run.get("outcome"), run.get("reason"))


def _events(conn, intent_id: str) -> list[str]:
    return [e["event"] for e in read_events(conn, intent_id)]


def _event(conn, intent_id: str, name: str) -> dict:
    """The data of the mandate's last event named `name`, or {}."""
    found = [e["data"] for e in read_events(conn, intent_id) if e["event"] == name]
    return found[-1] if found else {}


def _posts(service: StandInService, path: str) -> int:
    return len([r for r in service.requests if r.method == "POST" and r.url.path == path])


def _started(make_api, conn, fresh_user, *, mode: str = "autonomous"):
    """A fresh user and tee mandate with no run yet, and the app: (api, user_id, intent_id)."""
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id, mode=mode)
    api = make_api()
    no_run = (_detail(api, user_id, intent_id)["latest_run"], read_events(conn, intent_id))
    assert no_run == (None, []), "tee mandate already has a run"
    return api, user_id, intent_id


# LLMAgent


def test_llm_agent_posts_the_request_and_returns_the_proposal():
    product = {
        "product_id": TEE_PRODUCT,
        "prod_name": "R-neck Allington",
        "category": "T-shirt",
        "detail_desc": TEE_DESC,
        "seller_id": "sel_03",
        "variants": [{"variant_id": TEE_VARIANT, "color": "Black", "size": "M", "price": 1299}],
    }
    searched = {
        "kind": "search",
        "filters": {"category": "T-shirt", "color": "Black", "size": "M", "max_price": 1500},
        "rationale": "first search",
    }
    request = {
        "slots": [SLOT],
        "max_total": 4000,
        "seller_allowlist": ["sel_03"],
        "history": [{"proposal": searched, "results": [product], "rejections": []}],
    }
    filters = {"q": None, "category": "Trousers", "color": "Navy", "size": "XL"}
    proposal = {
        "kind": "search",
        "filters": {**filters, "max_price": 2345},
        "rationale": "stand-in answer 7",
    }
    agent, requests = _agent(httpx.Response(200, json=proposal))

    answer = agent.step(request)

    sent = [(r.method, r.url.path) for r in requests]
    assert sent == [("POST", "/agent/step")], "did not post once to /agent/step"
    assert json.loads(requests[0].content) == request, "request body is not the step request"
    assert isinstance(answer, dict) and answer == proposal, "proposal not returned unchanged"


def test_llm_agent_passes_a_malformed_proposal_through():
    proposal = {"kind": "buy", "items": "x", "rationale": "r"}
    agent, _ = _agent(httpx.Response(200, json=proposal))

    answer = agent.step({"slots": [], "max_total": None, "seller_allowlist": None, "history": []})

    assert answer == proposal, "malformed proposal not passed through"


def test_llm_agent_error_status_is_unavailable():
    agent, _ = _agent(httpx.Response(503, json=SERVICE_503))

    with pytest.raises(LLMUnavailable):
        agent.step({"slots": [], "max_total": None, "seller_allowlist": None, "history": []})


def test_llm_agent_non_object_is_unavailable():
    agent, _ = _agent(httpx.Response(200, json=[{"kind": "search"}]))

    with pytest.raises(LLMUnavailable):
        agent.step({"slots": [], "max_total": None, "seller_allowlist": None, "history": []})


def test_llm_agent_non_json_is_unavailable():
    agent, _ = _agent(httpx.Response(200, text="<html>busy</html>"))

    with pytest.raises(LLMUnavailable):
        agent.step({"slots": [], "max_total": None, "seller_allowlist": None, "history": []})


def test_llm_agent_refused_connection_is_unavailable():
    agent, _ = _agent(httpx.ConnectError("refused"))

    with pytest.raises(LLMUnavailable):
        agent.step({"slots": [], "max_total": None, "seller_allowlist": None, "history": []})


def test_llm_agent_timeout_is_unavailable():
    agent, _ = _agent(httpx.ReadTimeout("slow"))

    with pytest.raises(LLMUnavailable):
        agent.step({"slots": [], "max_total": None, "seller_allowlist": None, "history": []})


# Runs on the app's default agent


def test_default_agent_is_the_llm_service(catalog, make_api, conn, fresh_user, service):
    api, user_id, intent_id = _started(make_api, conn, fresh_user, mode="confirm")

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    assert _posts(service, "/agent/step") >= 2, "app did not call /agent/step"
    assert _ended(detail) == ("completed", "awaiting_approval", None), (
        "confirm run did not end awaiting_approval"
    )
    items = (detail["latest_cart"] or {}).get("items", [])
    assert [item["variant_id"] for item in items] == [TEE_VARIANT], "cart is not the tee"


def test_agent_outage_fails_the_run_llm_unavailable(catalog, make_api, conn, fresh_user, service):
    service.step_default = UNAVAILABLE
    api, user_id, intent_id = _started(make_api, conn, fresh_user)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    events = _events(conn, intent_id)
    failed = _event(conn, intent_id, "run.failed")
    assert _ended(detail) == ("failed", None, "llm_unavailable"), (
        "agent outage did not fail the run as llm_unavailable"
    )
    assert events == ["run.started", "run.failed"], "unexpected events for an agent outage"
    assert failed.get("reason") == "llm_unavailable", "run.failed reason is not llm_unavailable"
    calls = (_posts(service, "/agent/step"), _posts(service, "/judge"))
    assert calls == (1, 0), "agent step retried or judge called"
    assert detail["mandate"]["status"] == "APPROVED", "outage moved the mandate"
    assert detail["latest_cart"] is None, "outage left a cart"


def test_agent_outage_mid_run_keeps_the_logged_steps(catalog, make_api, conn, fresh_user, service):
    service.step_answers = {1: SCRIPTED, 2: httpx.ConnectError("refused")}
    api, user_id, intent_id = _started(make_api, conn, fresh_user)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    events = _events(conn, intent_id)
    step = _event(conn, intent_id, "agent.step")
    assert _ended(detail) == ("failed", None, "llm_unavailable"), (
        "mid-run outage did not fail the run as llm_unavailable"
    )
    assert events == ["run.started", "agent.step", "run.failed"], "logged step not kept"
    assert step.get("accepted") is True, "first step not accepted"
    again = api.post(f"/intents/{intent_id}/run", headers=_as(user_id))
    assert again.status_code == 202, "failed run blocked the next run"


def test_agent_timeout_fails_the_run_llm_unavailable(catalog, make_api, conn, fresh_user, service):
    service.step_default = httpx.ReadTimeout("slow")
    api, user_id, intent_id = _started(make_api, conn, fresh_user)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    failed = _event(conn, intent_id, "run.failed")
    assert _ended(detail) == ("failed", None, "llm_unavailable"), (
        "agent timeout did not fail the run as llm_unavailable"
    )
    assert failed.get("reason") == "llm_unavailable", "run.failed reason is not llm_unavailable"


def test_judge_outage_still_completes_the_run(catalog, make_api, conn, fresh_user, service):
    service.judge_status = 503
    api, user_id, intent_id = _started(make_api, conn, fresh_user)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    verdict = detail["verdict"] or {}
    rows = {row["constraint"]: row for row in verdict.get("constraints", [])}
    soft = rows.get("slot1.soft.s1", {})
    assert _ended(detail) == ("completed", "blocked", None), "judge outage did not end blocked"
    assert (soft.get("result"), soft.get("model", "absent")) == ("exception", None), (
        "judge outage soft row is not exception without a model"
    )
