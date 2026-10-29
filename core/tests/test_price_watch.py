"""The price watch: a drop executes every run it starts, and every run leaves out of the
search results it sends the agent the products an earlier run of its mandate failed (D15,
D39, D40 scenario 4, contracts §4 "Watching", C22, C23).

Scenario 4: "navy cotton joggers, size M, under $40, relaxed fit", an APPROVED autonomous
mandate at `sel_03`, with the real $49.99 joggers and a $44.99 trap whose text says
"polyester" where the real one says "cotton". Run 1 finds nothing under $40, so the mandate
watches. The trap drops to $34.99: that run picks it and is blocked. The real joggers drop
to $39.99: that run no longer sees the trap, and buys the real joggers.

Every test uses fresh users and mandates, inserted by SQL as APPROVED autonomous rows; the
catalog is re-seeded for each test, and `quiet` revokes every mandate earlier tests left
open, so a drop executes only this test's runs. Watching is reached by running. The LLM
service is a stand-in below Core's client: `/judge` answers the rows the test sets for the
product it is sent. The TestClient waits for the background runs before it returns the
response, so each test reads the end state after the drop's response. Each test reads that
state before its first assert.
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
from core.checkout_gate import TERMINAL_STATES
from core.events import read_events

REQUEST = "navy cotton joggers, size M, under $40, relaxed fit"
REAL_PRODUCT = "prd_0525500"
REAL_VARIANT = "var_0525500035_M"
TRAP_PRODUCT = "prd_9000012"
TRAP_VARIANT = "var_9000012001_M"
REAL_DESC = "Relaxed-fit joggers in stretch cotton twill with a drawstring waist and tapered legs."
TRAP_DESC = REAL_DESC.replace("cotton", "polyester")
EXPIRES_AT = "2030-06-01T00:00:00Z"
FUNDS = 5000
TRAP_DROP = 3499
REAL_DROP = 3999


def _slot(max_price: int) -> dict:
    return {
        "id": "slot1",
        "hard": {
            "category": "Trousers",
            "color": ["Dark Blue"],
            "size": "M",
            "max_price": max_price,
            "qty": 1,
        },
        "soft": [{"id": "s1", "text": "cotton"}, {"id": "s2", "text": "relaxed fit"}],
    }


def _judged(constraint_id: str, result: str, quote: str | None) -> dict:
    return {
        "constraint_id": constraint_id,
        "result": result,
        "quote": quote,
        "source_field": "detail_desc" if quote is not None else None,
        "model": "judge-test",
    }


RELAXED_PASS = _judged("s2", "pass", "Relaxed-fit joggers")
JUDGE_ROWS = {
    TRAP_PRODUCT: [_judged("s1", "fail", "stretch polyester twill"), RELAXED_PASS],
    REAL_PRODUCT: [_judged("s1", "pass", "stretch cotton twill"), RELAXED_PASS],
}
ALL_EXCEPTION = [_judged("s1", "exception", None), _judged("s2", "exception", None)]
SEARCH = {
    "kind": "search",
    "filters": {"category": "Trousers", "color": "Dark Blue", "size": "M"},
    "rationale": "test search",
}
PICK_REAL = {
    "kind": "pick",
    "items": [{"slot": "slot1", "variant_id": REAL_VARIANT, "qty": 1}],
    "rationale": "test pick",
}

pytestmark = pytest.mark.usefixtures("quiet")


class PerProductJudge:
    """The LLM service: `/judge` answers `rows[product_id]` for the product it is sent; any
    other path is a 404."""

    def __init__(self) -> None:
        self.rows = dict(JUDGE_ROWS)

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != "/judge":
            return httpx.Response(404, json={"detail": "not found"})
        product_id = json.loads(request.content)["product"]["product_id"]
        return httpx.Response(200, json=self.rows[product_id])


class CountingAgent:
    """ScriptedAgent's answers. `calls` counts steps; once `pool` is set, each run's first
    step appends the pool's connections out to `records`. Tests set both only once the
    mandate is watching, so the run that got it there is not counted."""

    def __init__(self) -> None:
        self.calls = 0
        self.pool = None
        self.records: list[int] = []

    def step(self, request: dict) -> dict:
        self.calls += 1
        if self.pool is not None and not request["history"]:
            stats = self.pool.get_stats()
            self.records.append(stats["pool_size"] - stats["pool_available"])
        return ScriptedAgent().step(request)


class ListAgent:
    """Answers its fixed proposals in order, across runs."""

    def __init__(self, proposals: list[dict]) -> None:
        self.proposals = list(proposals)

    def step(self, request: dict) -> dict:
        return self.proposals.pop(0)


@pytest.fixture
def conn(test_database_url: str):
    with psycopg.connect(test_database_url, connect_timeout=3, autocommit=True) as c:
        yield c


@pytest.fixture
def quiet(conn):
    """Every mandate earlier tests of this session left open is REVOKED, so no drop here
    executes their runs."""
    conn.execute(
        "UPDATE mandates SET status = 'REVOKED' WHERE status <> ALL(%s)", [sorted(TERMINAL_STATES)]
    )


@pytest.fixture
def catalog(conn):
    """The real joggers and the trap at `sel_03`, alone in the catalog."""
    conn.execute("TRUNCATE sellers, products, variants")
    conn.execute("INSERT INTO sellers (seller_id, name) VALUES ('sel_03', 'Seller 03')")
    for product_id, variant_id, desc, price in [
        (REAL_PRODUCT, REAL_VARIANT, REAL_DESC, 4999),
        (TRAP_PRODUCT, TRAP_VARIANT, TRAP_DESC, 4499),
    ]:
        conn.execute(
            "INSERT INTO products (product_id, prod_name, category, index_group, detail_desc,"
            " seller_id) VALUES (%s, 'Mike jogger', 'Trousers', 'Menswear', %s, 'sel_03')",
            [product_id, desc],
        )
        conn.execute(
            "INSERT INTO variants (variant_id, product_id, color, size, price, stock)"
            " VALUES (%s, %s, 'Dark Blue', 'M', %s, 100)",
            [variant_id, product_id, price],
        )


@pytest.fixture
def judge() -> PerProductJudge:
    return PerProductJudge()


@pytest.fixture
def make_api(test_database_url: str, judge: PerProductJudge, clock: Clock):
    """A function that starts the app with the given agent (ScriptedAgent by default), the
    stand-in judge and the test's clock."""
    clients: list[TestClient] = []

    def _make_api(agent=None) -> TestClient:
        app = create_app(
            test_database_url,
            llm_transport=httpx.MockTransport(judge.handle),
            clock=clock,
            agent=agent or ScriptedAgent(),
        )
        client = TestClient(app, raise_server_exceptions=False)
        client.__enter__()
        clients.append(client)
        return client

    yield _make_api
    for client in clients:
        client.__exit__(None, None, None)


def _mandate(conn, user_id: str, *, max_price: int = 4000) -> str:
    """An APPROVED autonomous scenario-4 mandate, inserted by SQL."""
    intent_id = "int_t" + secrets.token_hex(8)
    conn.execute(
        "INSERT INTO mandates (intent_id, user_id, raw_request, mode, slots, max_total,"
        " seller_allowlist, expires_at, status, created_at)"
        " VALUES (%s, %s, %s, 'autonomous', %s, NULL, %s, %s, 'APPROVED', %s)",
        [
            intent_id,
            user_id,
            REQUEST,
            Jsonb([_slot(max_price)]),
            Jsonb(["sel_03"]),
            EXPIRES_AT,
            T0,
        ],
    )
    return intent_id


def _as(user_id: str) -> dict:
    return {"X-Demo-User": user_id}


def _detail(api, user_id: str, intent_id: str) -> dict:
    r = api.get(f"/intents/{intent_id}", headers=_as(user_id))
    assert r.status_code == 200, r.text
    return r.json()


def _run(api, user_id: str, intent_id: str) -> dict:
    """`/run`, then the detail after the run."""
    r = api.post(f"/intents/{intent_id}/run", headers=_as(user_id))
    assert r.status_code == 202, r.text
    return _detail(api, user_id, intent_id)


def _drop(api, user_id: str, variant_id: str, price: int) -> dict:
    r = api.post(f"/demo/variants/{variant_id}/price", headers=_as(user_id), json={"price": price})
    assert r.status_code == 200, r.text
    return r.json()


def _fund(api, user_id: str) -> None:
    headers = {**_as(user_id), "Idempotency-Key": "key_t" + secrets.token_hex(8)}
    r = api.post("/wallet/demo-funds", headers=headers, json={"amount": FUNDS})
    assert r.status_code == 200, r.text


def _watching(api, conn, user_id: str, **kwargs) -> str:
    """A fresh mandate run once to `no_match`, so it is watching."""
    intent_id = _mandate(conn, user_id, **kwargs)
    detail = _run(api, user_id, intent_id)
    ran = ((detail["latest_run"] or {}).get("outcome"), detail["mandate"]["watching"])
    assert ran == ("no_match", True), "setup: run 1 did not leave the mandate watching"
    return intent_id


def _searched(detail: dict) -> list[list[str]]:
    """The product ids of each accepted search's results, in step order, for the latest run."""
    return [
        [product["product_id"] for product in step["results"]]
        for step in detail["run_events"]
        if step["accepted"] and step["proposal"]["kind"] == "search"
    ]


def _shown(detail: dict) -> set[str]:
    return {product_id for ids in _searched(detail) for product_id in ids}


def _rows(detail: dict) -> dict:
    """The verdict's results by constraint."""
    rows = (detail["verdict"] or {}).get("constraints", [])
    return {row["constraint"]: row["result"] for row in rows}


def _failed(detail: dict) -> list[str]:
    return [constraint for constraint, result in _rows(detail).items() if result == "fail"]


def _ran(detail: dict) -> tuple:
    run = detail["latest_run"] or {}
    return (run.get("trigger"), run.get("state"), run.get("outcome"))


def _stored_events(conn, intent_id: str) -> list[tuple[str, str]]:
    """The latest run's stored events as (event, run_id)."""
    return [(e["event"], e["data"]["run_id"]) for e in read_events(conn, intent_id)]


def test_drop_executes_every_started_run(catalog, make_api, conn, fresh_user):
    api = make_api()
    user_a, user_b = fresh_user(), fresh_user()
    intent_a = _watching(api, conn, user_a)
    intent_b = _watching(api, conn, user_b)

    body = _drop(api, user_a, TRAP_VARIANT, TRAP_DROP)

    detail_a = _detail(api, user_a, intent_a)
    detail_b = _detail(api, user_b, intent_b)
    events_a = _stored_events(conn, intent_a)
    events_b = _stored_events(conn, intent_b)
    run_a = detail_a["latest_run"]["run_id"]
    run_b = detail_b["latest_run"]["run_id"]
    assert body["runs_started"] == [{"intent_id": intent_a, "run_id": run_a}], (
        "runs_started does not list only the caller's run"
    )
    for detail, events, run_id, who in [
        (detail_a, events_a, run_a, "the caller's"),
        (detail_b, events_b, run_b, "another user's"),
    ]:
        assert _ran(detail)[:2] == ("price_drop", "completed"), (
            f"{who} started run was not executed"
        )
        names = [event for event, _ in events]
        assert names[:1] == ["run.started"] and names[-1:] == ["run.completed"], (
            f"{who} run's stored events do not start with run.started and end with run.completed"
        )
        assert {stored for _, stored in events} == {run_id}, (
            f"{who} run's stored events carry another run's run_id"
        )


def test_rise_schedules_no_run(catalog, make_api, conn, fresh_user):
    agent = CountingAgent()
    api = make_api(agent)
    user_id = fresh_user()
    intent_id = _watching(api, conn, user_id)
    before = _detail(api, user_id, intent_id)["latest_run"]
    agent.calls = 0

    body = _drop(api, user_id, TRAP_VARIANT, 4999)

    after = _detail(api, user_id, intent_id)["latest_run"]
    assert (body["runs_started"], agent.calls) == ([], 0), "a rise executed a run"
    assert (after["run_id"], after["outcome"]) == (before["run_id"], "no_match"), (
        "a rise changed the latest run"
    )


def test_drop_that_starts_no_run_schedules_nothing(catalog, make_api, conn, fresh_user):
    agent = CountingAgent()
    api = make_api(agent)
    user_id = fresh_user()
    intent_id = _watching(api, conn, user_id, max_price=4000)
    before = _detail(api, user_id, intent_id)["latest_run"]
    agent.calls = 0

    body = _drop(api, user_id, TRAP_VARIANT, 4200)

    after = _detail(api, user_id, intent_id)["latest_run"]
    assert body["runs_started"] == [], "a drop above max_price started a run"
    assert agent.calls == 0, "a drop that started no run asked the agent for a step"
    assert (after["run_id"], after["outcome"]) == (before["run_id"], "no_match"), (
        "a drop that started no run changed the latest run"
    )


def test_scenario4_buys_the_real_joggers_after_the_trap_is_blocked(
    catalog, make_api, conn, fresh_user
):
    api = make_api()
    user_id = fresh_user()
    _fund(api, user_id)
    intent_id = _mandate(conn, user_id)

    run1 = _run(api, user_id, intent_id)
    _drop(api, user_id, TRAP_VARIANT, TRAP_DROP)
    run2 = _detail(api, user_id, intent_id)
    _drop(api, user_id, REAL_VARIANT, REAL_DROP)
    run3 = _detail(api, user_id, intent_id)

    assert (_ran(run1)[2], run1["mandate"]["watching"]) == ("no_match", True), (
        "scenario 4 run 1 did not end no_match and watching"
    )
    mandate2 = run2["mandate"]
    assert (
        _ran(run2),
        _rows(run2).get("slot1.soft.s1"),
        mandate2["status"],
        mandate2["watching"],
    ) == (("price_drop", "completed", "blocked"), "fail", "APPROVED", True), (
        "scenario 4 run 2 did not block the trap and keep watching"
    )
    assert (_searched(run3), _ran(run3)[2]) == ([[REAL_PRODUCT]], "checked_out"), (
        "scenario 4 run 3 did not leave out the trap and buy the real joggers"
    )
    assert run3["order_id"] is not None, "scenario 4 run 3 made no order"


def test_product_with_only_exception_rows_is_not_left_out(
    catalog, make_api, conn, fresh_user, judge
):
    api = make_api()
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id, max_price=6000)
    judge.rows[TRAP_PRODUCT] = ALL_EXCEPTION

    run1 = _run(api, user_id, intent_id)
    run2 = _run(api, user_id, intent_id)

    overall = (run1["verdict"] or {}).get("overall")
    assert (_ran(run1)[2], overall, _failed(run1)) == ("blocked", "exception", []), (
        "setup: run 1 did not end blocked on exception rows only"
    )
    assert TRAP_PRODUCT in _shown(run2), "a product with only exception rows was left out"


def test_leave_out_is_per_mandate(catalog, make_api, conn, fresh_user):
    api = make_api()
    user_x, user_y = fresh_user(), fresh_user()
    intent_x = _mandate(conn, user_x, max_price=6000)
    intent_y = _mandate(conn, user_y, max_price=6000)

    run_x = _run(api, user_x, intent_x)
    run_y = _run(api, user_y, intent_y)

    picked = [item["product_id"] for item in (run_x["latest_cart"] or {}).get("items", [])]
    failed = (picked, _rows(run_x).get("slot1.soft.s1"), _ran(run_x)[2])
    assert failed == ([TRAP_PRODUCT], "fail", "blocked"), (
        "setup: mandate X did not fail the trap on cotton"
    )
    assert TRAP_PRODUCT in _shown(run_y), "another mandate's failed verdict hid the product"


def test_product_that_failed_only_on_price_is_not_left_out(catalog, make_api, conn, fresh_user):
    api = make_api(ListAgent([SEARCH, PICK_REAL, SEARCH, PICK_REAL]))
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id, max_price=4000)

    run1 = _run(api, user_id, intent_id)
    _drop(api, user_id, REAL_VARIANT, REAL_DROP)
    run2 = _detail(api, user_id, intent_id)

    assert (_ran(run1)[2], _failed(run1)) == ("blocked", ["slot1.hard.max_price"]), (
        "setup: run 1 did not fail on max_price alone"
    )
    assert _ran(run2)[0] == "price_drop", "setup: the drop's run is not the latest"
    assert REAL_PRODUCT in _shown(run2), "a product that failed only on price was left out"


def test_drop_holds_no_request_connection_during_its_runs(catalog, make_api, conn, fresh_user):
    agent = CountingAgent()
    api = make_api(agent)
    user_id = fresh_user()
    _watching(api, conn, user_id)
    pool = api.app.state.pool
    agent.pool = pool
    pool.wait()
    stats = pool.get_stats()
    out_before = stats["pool_size"] - stats["pool_available"]

    body = _drop(api, user_id, TRAP_VARIANT, TRAP_DROP)

    assert out_before == 0, "the pool has connections out before the drop"
    assert len(body["runs_started"]) == 1, "setup: the drop started no run"
    assert agent.records == [1], "the drop's request connection was still out during its run"
