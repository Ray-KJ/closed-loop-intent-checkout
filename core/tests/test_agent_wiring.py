"""Agent wiring: demo scenes 1 and 3 run end to end through `execute_run`, and a run whose
mandate is revoked or expires mid-run ends `stopped` (D7, D14, D23, D33, D40, contracts §4
"Runs and watching", §5 "Core <-> LLM service").

Scene 1: a black size-M tee at or under $15 from the store picked in the form (`sel_03`),
an APPROVED autonomous mandate; the run buys it, escrow holds the price, and delivery
releases it. Scene 3: the same tee in confirm mode with "machine washable" added, which the
judge cannot tell; the run waits for the passkey approval and the order ends
`COMPLETED_WITH_EXCEPTIONS`. A cheaper decoy tee from `sel_07` sits in the same catalog, so
an agent that ignores the allowlist picks it and the run ends `blocked`.

Every database test uses a fresh user and mandate, inserted by SQL; the catalog is re-seeded
for each test. The LLM service is a stand-in below Core's client: `/judge` answers the rows
the test sets, each with a `model`, and any other path is a 404. Hooks on the judge or the
agent revoke the mandate, change the tee's price or stock, or move the clock mid-run. The
TestClient waits for the run's background task, so each test reads the end state after the
`/run` response. Each test reads that state before its first assert, so `pytest -l` on a
failure shows it.
"""

import copy
import secrets
from datetime import UTC, datetime

import httpx
import psycopg
import pytest
from checkout_helpers import approval_body, b64, challenge_of, enrolled_actor
from conftest import T0, Clock
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from core import fulfilment
from core.agent import ScriptedAgent
from core.app import create_app
from core.db import CONNECT_KWARGS
from core.events import read_events

TEE_PRODUCT = "prd_0386859"
TEE_VARIANT = "var_0386859006_M"
TEE_DESC = "T-shirt in premium cotton jersey."
DECOY_PRODUCT = "prd_9100001"
DECOY_VARIANT = "var_9100001001_M"
DECOY_DESC = "Basic tee in a soft jersey."
EXPIRES_AT = "2030-06-01T00:00:00Z"
EXPIRY = datetime(2030, 6, 1, tzinfo=UTC)
FUNDS = 5000

SCENE1_SLOT = {
    "id": "slot1",
    "hard": {"category": "T-shirt", "color": ["Black"], "size": "M", "max_price": 1500, "qty": 1},
    "soft": [{"id": "s1", "text": "cotton"}],
}
SCENE3_SLOT = {
    **SCENE1_SLOT,
    "soft": [{"id": "s1", "text": "cotton"}, {"id": "s2", "text": "machine washable"}],
}
S1_PASS = {
    "constraint_id": "s1",
    "result": "pass",
    "quote": "premium cotton jersey",
    "source_field": "detail_desc",
    "model": "judge-test",
}
S1_FAIL = {**S1_PASS, "result": "fail"}
S2_EXCEPTION = {
    "constraint_id": "s2",
    "result": "exception",
    "quote": None,
    "source_field": None,
    "model": "judge-test",
}
REQUEST_KEYS = {"slots", "max_total", "seller_allowlist", "history"}
HISTORY_KEYS = {"proposal", "results", "rejections"}
PROPOSAL_KEYS = [{"kind", "filters", "rationale"}, {"kind", "items", "rationale"}]


class StandInJudge:
    """The LLM service: records each request; `/judge` runs `hook` (if set), then answers
    `rows`."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.rows: list[dict] = [S1_PASS]
        self.hook = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path != "/judge":
            return httpx.Response(404, json={"detail": "not found"})
        if self.hook is not None:
            self.hook()
        return httpx.Response(200, json=self.rows)


class HookAgent:
    """ScriptedAgent, with `hook` run on its `nth` call before it answers."""

    def __init__(self, nth: int, hook) -> None:
        self.nth = nth
        self.hook = hook
        self.calls = 0

    def step(self, request: dict) -> dict:
        self.calls += 1
        if self.calls == self.nth:
            self.hook()
        return ScriptedAgent().step(request)


class RecordingAgent:
    """ScriptedAgent, keeping a copy of every request and proposal."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.proposals: list[dict] = []

    def step(self, request: dict) -> dict:
        self.requests.append(copy.deepcopy(request))
        proposal = ScriptedAgent().step(request)
        self.proposals.append(copy.deepcopy(proposal))
        return proposal


@pytest.fixture
def conn(test_database_url: str):
    with psycopg.connect(test_database_url, connect_timeout=3, autocommit=True) as c:
        yield c


@pytest.fixture
def catalog(conn):
    """The scene tee at `sel_03` and the cheaper decoy at `sel_07`, alone in the catalog."""
    conn.execute("TRUNCATE sellers, products, variants")
    conn.execute(
        "INSERT INTO sellers (seller_id, name)"
        " VALUES ('sel_03', 'Seller 03'), ('sel_07', 'Seller 07')"
    )
    for product_id, variant_id, name, desc, price, seller_id in [
        (TEE_PRODUCT, TEE_VARIANT, "R-neck Allington", TEE_DESC, 1299, "sel_03"),
        (DECOY_PRODUCT, DECOY_VARIANT, "Basic tee", DECOY_DESC, 999, "sel_07"),
    ]:
        conn.execute(
            "INSERT INTO products (product_id, prod_name, category, index_group, detail_desc,"
            " seller_id) VALUES (%s, %s, 'T-shirt', 'Menswear', %s, %s)",
            [product_id, name, desc, seller_id],
        )
        conn.execute(
            "INSERT INTO variants (variant_id, product_id, color, size, price, stock)"
            " VALUES (%s, %s, 'Black', 'M', %s, 5)",
            [variant_id, product_id, price],
        )


@pytest.fixture
def judge() -> StandInJudge:
    return StandInJudge()


@pytest.fixture
def make_api(test_database_url: str, judge: StandInJudge, clock: Clock):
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


def _mandate(conn, user_id: str, *, mode: str = "autonomous", slot: dict = SCENE1_SLOT) -> str:
    """An APPROVED scene mandate, inserted by SQL."""
    intent_id = "int_t" + secrets.token_hex(8)
    conn.execute(
        "INSERT INTO mandates (intent_id, user_id, raw_request, mode, slots, max_total,"
        " seller_allowlist, expires_at, status, created_at)"
        " VALUES (%s, %s, 'black tee, size M, under $15', %s, %s, NULL, %s, %s, 'APPROVED', %s)",
        [intent_id, user_id, mode, Jsonb([slot]), Jsonb(["sel_03"]), EXPIRES_AT, T0],
    )
    return intent_id


def _as(user_id: str) -> dict:
    return {"X-Demo-User": user_id}


def _detail(api, user_id: str, intent_id: str) -> dict:
    r = api.get(f"/intents/{intent_id}", headers=_as(user_id))
    assert r.status_code == 200, r.text
    return r.json()


def _fresh(api, conn, user_id: str, intent_id: str) -> None:
    detail = _detail(api, user_id, intent_id)
    no_run = (detail["latest_run"], read_events(conn, intent_id))
    assert no_run == (None, []), "scene mandate already has a run"


def _fund(api, user_id: str, cents: int = FUNDS) -> None:
    headers = {**_as(user_id), "Idempotency-Key": "key_t" + secrets.token_hex(8)}
    r = api.post("/wallet/demo-funds", headers=headers, json={"amount": cents})
    assert r.status_code == 200, r.text


def _wallet(api, user_id: str) -> dict:
    r = api.get("/wallet", headers=_as(user_id))
    assert r.status_code == 200, r.text
    return r.json()


def _run(api, user_id: str, intent_id: str) -> None:
    r = api.post(f"/intents/{intent_id}/run", headers=_as(user_id))
    assert r.status_code == 202, r.text


def _ended(detail: dict) -> tuple:
    run = detail["latest_run"] or {}
    return (run.get("state"), run.get("outcome"), run.get("reason"))


def _steps(conn, intent_id: str) -> list[int]:
    return [e["data"]["step"] for e in read_events(conn, intent_id) if e["event"] == "agent.step"]


def _event(conn, intent_id: str, name: str) -> dict:
    """The data of the mandate's last event named `name`, or {}."""
    found = [e["data"] for e in read_events(conn, intent_id) if e["event"] == name]
    return found[-1] if found else {}


def _count(conn, table: str, intent_id: str) -> int:
    query = f"SELECT count(*) FROM {table} WHERE intent_id = %s"  # noqa: S608
    return conn.execute(query, [intent_id]).fetchone()[0]


def _stored(conn, intent_id: str) -> tuple:
    """The mandate's stored (status, checkout_hash)."""
    query = "SELECT status, checkout_hash FROM mandates WHERE intent_id = %s"
    return tuple(conn.execute(query, [intent_id]).fetchone())


def _revoke(url: str, user_id: str, intent_id: str) -> None:
    """The call `/revoke` makes, on a connection of its own."""
    with psycopg.connect(url, **CONNECT_KWARGS) as c:
        fulfilment.revoke(c, intent_id, user_id=user_id, now=T0)


def _set_tee(url: str, column: str, value: int) -> None:
    query = f"UPDATE variants SET {column} = %s WHERE variant_id = %s"  # noqa: S608
    with psycopg.connect(url, **CONNECT_KWARGS) as c:
        c.execute(query, [value, TEE_VARIANT])


def _judged(judge: StandInJudge) -> int:
    return len([r for r in judge.requests if r.url.path == "/judge"])


def _ship_and_deliver(api, user_id: str, order_id: str) -> dict:
    """Ship and deliver the order with `{matches: true}`; return the order's detail."""
    shipped = api.post(f"/orders/{order_id}/ship", headers=_as(user_id))
    assert shipped.status_code == 200, shipped.text
    delivered = api.post(
        f"/orders/{order_id}/deliver", headers=_as(user_id), json={"matches": True}
    )
    assert delivered.status_code == 200, delivered.text
    r = api.get(f"/orders/{order_id}", headers=_as(user_id))
    assert r.status_code == 200, r.text
    return r.json()


def _scene(make_api, conn, fresh_user, *, agent=None, mode="autonomous", slot=SCENE1_SLOT):
    """A fresh user and scene mandate, and the app: (api, user_id, intent_id)."""
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id, mode=mode, slot=slot)
    api = make_api(agent)
    _fresh(api, conn, user_id, intent_id)
    return api, user_id, intent_id


def _product(product_id: str, variant_id: str, seller_id: str, price: int) -> dict:
    return {
        "product_id": product_id,
        "prod_name": "Test tee",
        "category": "T-shirt",
        "detail_desc": "Test",
        "seller_id": seller_id,
        "variants": [{"variant_id": variant_id, "color": "Black", "size": "M", "price": price}],
    }


# Scene 1


def test_scene1_run_checks_out_and_delivery_completes(catalog, make_api, conn, fresh_user):
    api, user_id, intent_id = _scene(make_api, conn, fresh_user)
    _fund(api, user_id)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    completed = _event(conn, intent_id, "run.completed")
    wallet = _wallet(api, user_id)
    assert _ended(detail) == ("completed", "checked_out", None), (
        "scene 1 run did not end checked_out"
    )
    order_id = detail["order_id"]
    reported = (completed.get("status"), completed.get("reason"), completed.get("order_id"))
    assert order_id is not None and reported == ("FULFILLING", None, order_id), (
        "run.completed does not carry the order"
    )
    items = (detail["latest_cart"] or {}).get("items", [])
    assert [item["variant_id"] for item in items] == [TEE_VARIANT], "scene 1 bought the wrong tee"
    assert (wallet["balance"], wallet["escrow_held"]) == (3701, 1299), (
        "checkout did not move the price into escrow"
    )
    order = _ship_and_deliver(api, user_id, order_id)
    held = _wallet(api, user_id)["escrow_held"]
    assert (order["status"], order["escrow"], held) == ("COMPLETED", "RELEASED", 0), (
        "scene 1 delivery did not end COMPLETED with escrow released"
    )


def test_scripted_agent_picks_only_from_allowed_sellers():
    results = [  # the decoy first and cheapest, so a missing filter picks it
        _product(DECOY_PRODUCT, DECOY_VARIANT, "sel_07", 999),
        _product(TEE_PRODUCT, TEE_VARIANT, "sel_03", 1299),
    ]
    search = {
        "kind": "search",
        "filters": {"category": "T-shirt", "color": "Black", "size": "M", "max_price": 1500},
        "rationale": "test search",
    }
    request = {
        "slots": [SCENE1_SLOT],
        "max_total": None,
        "seller_allowlist": ["sel_03"],
        "history": [{"proposal": search, "results": results}],
    }

    allowed = ScriptedAgent().step(request)
    unfiltered = ScriptedAgent().step({**request, "seller_allowlist": None})

    picked = [item["variant_id"] for item in allowed.get("items", [])]
    assert picked == [TEE_VARIANT], "scripted agent picked a seller outside the allowlist"
    cheapest = [item["variant_id"] for item in unfiltered.get("items", [])]
    assert cheapest == [DECOY_VARIANT], "scripted agent with no allowlist did not pick the cheapest"


def test_agent_request_is_the_contract_shape(catalog, make_api, conn, fresh_user):
    agent = RecordingAgent()
    api, user_id, intent_id = _scene(make_api, conn, fresh_user, agent=agent)
    _fund(api, user_id)

    _run(api, user_id, intent_id)

    requests, proposals = agent.requests, agent.proposals
    assert len(requests) >= 2, "agent was not called"
    shaped = all(
        set(request) == REQUEST_KEYS
        and request["seller_allowlist"] == ["sel_03"]
        and all(set(entry) == HISTORY_KEYS for entry in request["history"])
        for request in requests
    )
    assert shaped, "agent request is not the contract's /agent/step shape"
    assert all(set(proposal) in PROPOSAL_KEYS for proposal in proposals), (
        "scripted agent's proposal is not the contract's shape"
    )


# Scene 3


def test_scene3_run_awaits_approval(catalog, make_api, conn, fresh_user, judge):
    judge.rows = [S1_PASS, S2_EXCEPTION]
    api, user_id, intent_id = _scene(make_api, conn, fresh_user, mode="confirm", slot=SCENE3_SLOT)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    orders = _count(conn, "orders", intent_id)
    cart_hash = _event(conn, intent_id, "check.done").get("cart_hash")
    assert _ended(detail) == ("completed", "awaiting_approval", None), (
        "scene 3 run did not end awaiting_approval"
    )
    verdict = detail["verdict"] or {}
    rows = {row["constraint"]: row["result"] for row in verdict.get("constraints", [])}
    assert (verdict.get("overall"), rows.get("slot1.soft.s2")) == ("exception", "exception"), (
        "scene 3 verdict is not exception on machine washable"
    )
    mandate = detail["mandate"]
    left = (mandate["status"], mandate["checkout_hash"], mandate["watching"], orders)
    assert left == ("APPROVED", None, False, 0), "awaiting run moved money or wrote checkout_hash"
    options = detail["cart_approval_options"]
    assert options is not None and options["challenge"] == b64(challenge_of(cart_hash)), (
        "no cart approval options for the awaiting cart"
    )


def test_scene3_approval_and_delivery_complete_with_exceptions(
    catalog, make_api, conn, fresh_user, judge
):
    judge.rows = [S1_PASS, S2_EXCEPTION]
    api = make_api()
    actor = enrolled_actor(api, fresh_user)
    intent_id = _mandate(conn, actor.user_id, mode="confirm", slot=SCENE3_SLOT)
    _fresh(api, conn, actor.user_id, intent_id)
    _fund(api, actor.user_id)

    _run(api, actor.user_id, intent_id)

    detail = _detail(api, actor.user_id, intent_id)
    cart_hash = _event(conn, intent_id, "check.done").get("cart_hash")
    assert _ended(detail)[1] == "awaiting_approval", "scene 3 run did not end awaiting_approval"
    headers = {**_as(actor.user_id), "Idempotency-Key": "key_t" + secrets.token_hex(8)}
    r = api.post(
        f"/intents/{intent_id}/approve-cart",
        headers=headers,
        json=approval_body(actor, cart_hash),
    )
    body = r.json() if r.status_code == 200 else {}
    paid = (r.status_code, body.get("status"), body.get("order_id") is not None)
    assert paid == (200, "FULFILLING", True), "approve-cart did not pay the awaiting cart"
    order = _ship_and_deliver(api, actor.user_id, body["order_id"])
    assert (order["status"], order["escrow"]) == ("COMPLETED_WITH_EXCEPTIONS", "RELEASED"), (
        "scene 3 did not end COMPLETED_WITH_EXCEPTIONS"
    )


def test_confirm_fail_awaits_approval_without_options(catalog, make_api, conn, fresh_user, judge):
    judge.rows = [S1_FAIL, S2_EXCEPTION]
    api, user_id, intent_id = _scene(make_api, conn, fresh_user, mode="confirm", slot=SCENE3_SLOT)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    orders = _count(conn, "orders", intent_id)
    assert _ended(detail) == ("completed", "awaiting_approval", None), (
        "confirm run with a failed verdict did not end awaiting_approval"
    )
    seen = (
        (detail["verdict"] or {}).get("overall"),
        detail["cart_approval_options"],
        detail["mandate"]["watching"],
        orders,
    )
    assert seen == ("fail", None, False, 0), "a failed confirm cart is approvable or watching"


# Checkout failures


def test_unfunded_wallet_ends_checkout_failed(catalog, make_api, conn, fresh_user):
    api, user_id, intent_id = _scene(make_api, conn, fresh_user)
    assert _wallet(api, user_id)["balance"] == 0, "fresh user's wallet is not empty"

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    completed = _event(conn, intent_id, "run.completed")
    orders = _count(conn, "orders", intent_id)
    assert _ended(detail) == ("completed", "checkout_failed", "insufficient_funds"), (
        "unfunded run did not end checkout_failed insufficient_funds"
    )
    left = (completed.get("reason"), completed.get("status"), orders, detail["mandate"]["watching"])
    assert left == ("insufficient_funds", "APPROVED", 0, False), (
        "checkout_failed run left an order or a watch"
    )


def test_price_change_before_checkout_ends_cart_changed(
    catalog, make_api, conn, fresh_user, judge, test_database_url
):
    judge.hook = lambda: _set_tee(test_database_url, "price", 1399)
    api, user_id, intent_id = _scene(make_api, conn, fresh_user)
    _fund(api, user_id)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    orders = _count(conn, "orders", intent_id)
    balance = _wallet(api, user_id)["balance"]
    assert _ended(detail) == ("completed", "checkout_failed", "cart_changed"), (
        "price change did not end checkout_failed cart_changed"
    )
    assert (orders, balance, detail["mandate"]["status"]) == (0, FUNDS, "APPROVED"), (
        "a changed cart moved money"
    )


def test_stock_gone_before_checkout_ends_cart_changed(
    catalog, make_api, conn, fresh_user, judge, test_database_url
):
    judge.hook = lambda: _set_tee(test_database_url, "stock", 0)
    api, user_id, intent_id = _scene(make_api, conn, fresh_user)
    _fund(api, user_id)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    orders = _count(conn, "orders", intent_id)
    balance = _wallet(api, user_id)["balance"]
    assert _ended(detail) == ("completed", "checkout_failed", "cart_changed"), (
        "stock change did not end checkout_failed cart_changed"
    )
    assert (orders, balance) == (0, FUNDS), "a changed cart moved money"


# Stopping a run


def test_revoke_between_steps_stops_the_run(
    catalog, make_api, conn, fresh_user, judge, test_database_url
):
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    agent = HookAgent(1, lambda: _revoke(test_database_url, user_id, intent_id))
    api = make_api(agent)
    _fresh(api, conn, user_id, intent_id)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    steps = _steps(conn, intent_id)
    completed = _event(conn, intent_id, "run.completed")
    # Read for `pytest -l` (Scope 1's observation of the unchanged code).
    _observed = {"stored": _stored(conn, intent_id), "carts": _count(conn, "carts", intent_id)}
    carts = _observed["carts"]
    judged = _judged(judge)
    assert steps == [1], "run took another step after the revoke"
    assert _ended(detail) == ("completed", "stopped", "revoked"), (
        "run revoked between steps did not end stopped revoked"
    )
    reported = tuple(completed.get(k) for k in ("outcome", "reason", "status", "order_id"))
    assert reported == ("stopped", "revoked", "REVOKED", None), (
        "run.completed does not say stopped revoked"
    )
    assert (judged, carts) == (0, 0), "a revoked run checked a cart"


def test_revoke_during_the_pick_step_stops_before_the_check(
    catalog, make_api, conn, fresh_user, judge, test_database_url
):
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    agent = HookAgent(2, lambda: _revoke(test_database_url, user_id, intent_id))
    api = make_api(agent)
    _fresh(api, conn, user_id, intent_id)
    _fund(api, user_id)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    # Read for `pytest -l` (Scope 1's observation of the unchanged code).
    _observed = {"stored": _stored(conn, intent_id), "carts": _count(conn, "carts", intent_id)}
    carts = _observed["carts"]
    judged = _judged(judge)
    assert (judged, carts) == (0, 0), "judge was called after the mandate was revoked"
    assert _ended(detail) == ("completed", "stopped", "revoked"), (
        "run revoked during the pick did not end stopped revoked"
    )


def test_revoke_during_a_confirm_check_stops_the_run(
    catalog, make_api, conn, fresh_user, judge, test_database_url
):
    judge.rows = [S1_PASS, S2_EXCEPTION]
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id, mode="confirm", slot=SCENE3_SLOT)
    judge.hook = lambda: _revoke(test_database_url, user_id, intent_id)
    api = make_api()
    _fresh(api, conn, user_id, intent_id)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    # Read for `pytest -l` (Scope 1's observation of the unchanged code).
    _observed = {"stored": _stored(conn, intent_id), "carts": _count(conn, "carts", intent_id)}
    assert _ended(detail) == ("completed", "stopped", "revoked"), (
        "confirm run revoked during the check did not end stopped revoked"
    )
    left = (detail["mandate"]["status"], detail["cart_approval_options"])
    assert left == ("REVOKED", None), "revoked confirm mandate is still approvable"


def test_revoke_during_an_autonomous_check_stops_checkout(
    catalog, make_api, conn, fresh_user, judge, test_database_url
):
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    judge.hook = lambda: _revoke(test_database_url, user_id, intent_id)
    api = make_api()
    _fresh(api, conn, user_id, intent_id)
    _fund(api, user_id)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    # Read for `pytest -l` (Scope 1's observation of the unchanged code).
    _observed = {"stored": _stored(conn, intent_id), "carts": _count(conn, "carts", intent_id)}
    orders = _count(conn, "orders", intent_id)
    wallet = _wallet(api, user_id)
    assert _ended(detail) == ("completed", "stopped", "revoked"), (
        "autonomous run revoked during the check did not end stopped revoked"
    )
    assert (orders, wallet["balance"], wallet["escrow_held"]) == (0, FUNDS, 0), (
        "a revoked run moved money"
    )


def test_expiry_between_steps_stops_the_run(catalog, make_api, conn, fresh_user, clock):
    agent = HookAgent(1, lambda: setattr(clock, "now", EXPIRY))
    api, user_id, intent_id = _scene(make_api, conn, fresh_user, agent=agent)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    steps = _steps(conn, intent_id)
    stored = _stored(conn, intent_id)
    assert _ended(detail) == ("completed", "stopped", "expired"), (
        "run past expiry between steps did not end stopped expired"
    )
    assert steps == [1], "run took another step after expiry"
    assert (stored[0], detail["mandate"]["expired"]) == ("APPROVED", True), (
        "stopping on expiry wrote the mandate's status"
    )


def test_expiry_during_an_autonomous_check_stops_checkout(
    catalog, make_api, conn, fresh_user, judge, clock
):
    judge.hook = lambda: setattr(clock, "now", EXPIRY)
    api, user_id, intent_id = _scene(make_api, conn, fresh_user)
    _fund(api, user_id)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    stored = _stored(conn, intent_id)
    orders = _count(conn, "orders", intent_id)
    balance = _wallet(api, user_id)["balance"]
    assert _ended(detail) == ("completed", "stopped", "expired"), (
        "autonomous run expired during the check did not end stopped expired"
    )
    last = detail["log"][-1] if detail["log"] else {}
    moved = (stored[0], last.get("from"), last.get("to"), last.get("actor"), orders, balance)
    assert moved == ("EXPIRED", "APPROVED", "EXPIRED", "platform_ops", 0, FUNDS), (
        "checkout's expiry was not committed, or money moved"
    )
