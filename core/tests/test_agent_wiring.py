"""Agent wiring: demo scenes 1 and 3 run end to end through `execute_run`, and a run whose
mandate is revoked or expires mid-run ends `stopped` (D7, D14, D23, D33, D40, contracts §4
"Runs and watching", §5 "Core <-> LLM service").

Scene 1: a black size-M tee at or under $15 from the store picked in the form (`sel_03`),
an APPROVED autonomous mandate; the run buys it, escrow holds the price, and delivery
releases it. Scene 3: the same tee in confirm mode with "machine washable" added, which the
judge cannot tell; the run waits for the passkey approval and the order ends
`COMPLETED_WITH_EXCEPTIONS`. A cheaper decoy tee from `sel_07` sits in the same catalog, so
an agent that ignores the allowlist picks it and the run ends `blocked`. A confirm run whose
check fails ends `blocked` and watches, and `/approve-cart` refuses while a run of the
mandate is in progress (C39).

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

from core import checkout, fulfilment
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


def _confirm_scene(make_api, conn, fresh_user, *, agent=None):
    """A funded, enrolled user and a confirm scene 3 mandate, and the app:
    (api, actor, intent_id)."""
    api = make_api(agent)
    actor = enrolled_actor(api, fresh_user)
    intent_id = _mandate(conn, actor.user_id, mode="confirm", slot=SCENE3_SLOT)
    _fresh(api, conn, actor.user_id, intent_id)
    _fund(api, actor.user_id)
    return api, actor, intent_id


def _approve(api, actor, intent_id: str, cart_hash: str):
    """`/approve-cart` with a fresh key and a valid assertion over `cart_hash`."""
    headers = {**_as(actor.user_id), "Idempotency-Key": "key_t" + secrets.token_hex(8)}
    body = approval_body(actor, cart_hash)
    return api.post(f"/intents/{intent_id}/approve-cart", headers=headers, json=body)


def _reasons(r) -> list | None:
    """A refusal's `detail.reasons`, or None for any other body."""
    detail = r.json().get("detail") if r.status_code >= 400 else None
    return detail.get("reasons") if isinstance(detail, dict) else None


def _set_status(url: str, intent_id: str, status: str) -> None:
    """Move the mandate's status by hand, on a connection of its own."""
    with psycopg.connect(url, **CONNECT_KWARGS) as c:
        c.execute("UPDATE mandates SET status = %s WHERE intent_id = %s", [status, intent_id])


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


def test_confirm_fail_ends_blocked_and_watching(catalog, make_api, conn, fresh_user, judge):
    judge.rows = [S1_FAIL, S2_EXCEPTION]
    api, user_id, intent_id = _scene(make_api, conn, fresh_user, mode="confirm", slot=SCENE3_SLOT)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    completed = _event(conn, intent_id, "run.completed")
    orders = _count(conn, "orders", intent_id)
    assert _ended(detail) == ("completed", "blocked", None), (
        "confirm run with a failed verdict did not end blocked"
    )
    mandate = detail["mandate"]
    seen = (
        (detail["verdict"] or {}).get("overall"),
        detail["cart_approval_options"],
        mandate["watching"],
        mandate["status"],
        mandate["checkout_hash"],
        orders,
    )
    assert seen == ("fail", None, True, "APPROVED", None, 0), (
        "a failed confirm cart is approvable, not watching, or moved the mandate"
    )
    reported = (completed.get("outcome"), completed.get("status"))
    assert reported == ("blocked", "APPROVED"), "run.completed does not say blocked APPROVED"


def test_confirm_fail_watch_runs_on_a_price_drop(catalog, make_api, conn, fresh_user, judge):
    judge.rows = [S1_FAIL, S2_EXCEPTION]
    api, user_id, intent_id = _scene(make_api, conn, fresh_user, mode="confirm", slot=SCENE3_SLOT)
    _run(api, user_id, intent_id)
    detail = _detail(api, user_id, intent_id)
    before = (_ended(detail)[1], detail["mandate"]["watching"])
    assert before == ("blocked", True), "failed confirm cart is not watching before the drop"

    r = api.post(f"/demo/variants/{TEE_VARIANT}/price", headers=_as(user_id), json={"price": 1199})

    started = [s["intent_id"] for s in r.json()["runs_started"]] if r.status_code == 200 else None
    assert (r.status_code, started) == (200, [intent_id]), (
        "a failed confirm cart's watch started no run on a price drop"
    )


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


# Approval during a run, and a mandate moved by hand


def test_approve_cart_refuses_while_a_run_is_in_progress(
    catalog, make_api, conn, fresh_user, judge
):
    judge.rows = [S1_PASS, S2_EXCEPTION]
    api, actor, intent_id = _confirm_scene(make_api, conn, fresh_user)
    _run(api, actor.user_id, intent_id)
    detail = _detail(api, actor.user_id, intent_id)
    cart_hash = _event(conn, intent_id, "check.done").get("cart_hash")
    options = detail["cart_approval_options"] or {}
    approvable = (_ended(detail)[1], options.get("challenge"))
    assert cart_hash is not None and approvable == (
        "awaiting_approval",
        b64(challenge_of(cart_hash)),
    ), "run 1's cart is not approvable"
    conn.execute(
        "INSERT INTO runs (run_id, intent_id, trigger, state, started_at)"
        " VALUES (%s, %s, 'user', 'running', %s)",
        ["run_t" + secrets.token_hex(8), intent_id, T0],
    )

    r = _approve(api, actor, intent_id, cart_hash)

    stored = _stored(conn, intent_id)
    approvals = _count(conn, "approvals", intent_id)
    orders = _count(conn, "orders", intent_id)
    balance = _wallet(api, actor.user_id)["balance"]
    assert (r.status_code, _reasons(r)) == (409, ["run_in_progress"]), (
        "approve-cart was not refused while a run was in progress"
    )
    assert (stored[0], approvals, orders, balance) == ("APPROVED", 0, 0, FUNDS), (
        "a refused approval wrote or paid"
    )


def test_approve_cart_during_a_run_leaves_the_run_its_own_end(
    catalog, make_api, conn, fresh_user, judge, test_database_url
):
    judge.rows = [S1_PASS, S2_EXCEPTION]
    first: dict = {}
    outcomes: list[str] = []

    def approve_run_1s_cart() -> None:
        with psycopg.connect(test_database_url, **CONNECT_KWARGS) as c:
            try:
                checkout.approve_cart(
                    c,
                    first["intent_id"],
                    user_id=first["actor"].user_id,
                    assertion=approval_body(first["actor"], first["cart_hash"]),
                    idempotency_key="key_t" + secrets.token_hex(8),
                    now=T0,
                )
            except checkout.ApproveRefused as e:
                outcomes.append(e.reason)
            else:
                outcomes.append("paid")

    agent = HookAgent(3, approve_run_1s_cart)
    api, actor, intent_id = _confirm_scene(make_api, conn, fresh_user, agent=agent)
    _run(api, actor.user_id, intent_id)
    run_1 = _detail(api, actor.user_id, intent_id)["latest_run"] or {}
    cart_hash = _event(conn, intent_id, "check.done").get("cart_hash")
    assert (agent.calls, run_1.get("outcome")) == (2, "awaiting_approval"), (
        "run 1 did not end awaiting_approval in two agent calls"
    )
    first.update(intent_id=intent_id, actor=actor, cart_hash=cart_hash)

    _run(api, actor.user_id, intent_id)

    detail = _detail(api, actor.user_id, intent_id)
    orders = _count(conn, "orders", intent_id)
    assert outcomes == ["run_in_progress"], "approve-cart paid run 1's cart while run 2 was running"
    run_2 = detail["latest_run"] or {}
    ended = (_ended(detail), run_2.get("run_id") != run_1.get("run_id"))
    assert ended == (("completed", "awaiting_approval", None), True), (
        "run 2 did not end awaiting_approval on its own"
    )
    assert (detail["mandate"]["status"], orders) == ("APPROVED", 0), "run 1's cart was paid"


def test_run_finding_a_hand_moved_mandate_fails_internal_error(
    catalog, make_api, conn, fresh_user, test_database_url
):
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    agent = HookAgent(1, lambda: _set_status(test_database_url, intent_id, "FULFILLING"))
    api = make_api(agent)
    _fresh(api, conn, user_id, intent_id)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    steps = _steps(conn, intent_id)
    failed = _event(conn, intent_id, "run.failed")
    carts = _count(conn, "carts", intent_id)
    orders = _count(conn, "orders", intent_id)
    assert _ended(detail) == ("failed", None, "internal_error"), (
        "run finding a hand-moved mandate did not fail internal_error"
    )
    left = (steps, failed.get("reason"), carts, orders)
    assert left == ([1], "internal_error", 0, 0), "run went on after finding a moved mandate"


def test_run_while_a_cart_awaits_approval_replaces_the_cart(
    catalog, make_api, conn, fresh_user, judge, test_database_url
):
    judge.rows = [S1_PASS, S2_EXCEPTION]
    api, user_id, intent_id = _scene(make_api, conn, fresh_user, mode="confirm", slot=SCENE3_SLOT)
    _run(api, user_id, intent_id)
    run_1 = _detail(api, user_id, intent_id)
    h1 = _event(conn, intent_id, "check.done").get("cart_hash")
    options = run_1["cart_approval_options"] or {}
    assert h1 is not None and (_ended(run_1)[1], options.get("challenge")) == (
        "awaiting_approval",
        b64(challenge_of(h1)),
    ), "run 1's cart is not approvable"
    _set_tee(test_database_url, "price", 1199)

    _run(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)
    h2 = _event(conn, intent_id, "check.done").get("cart_hash")
    assert _ended(detail) == ("completed", "awaiting_approval", None), (
        "second run while a cart awaited approval did not end awaiting_approval"
    )
    new_run = detail["latest_run"]["run_id"] != run_1["latest_run"]["run_id"]
    options = detail["cart_approval_options"] or {}
    replaced = (new_run, h2 is not None and h2 != h1, options.get("challenge"))
    assert replaced == (True, True, b64(challenge_of(h2 or h1))), (
        "the new run's cart did not replace the awaiting one"
    )


def test_run_on_a_fulfilling_mandate_is_not_allowed(
    catalog, make_api, conn, fresh_user, test_database_url
):
    api, user_id, intent_id = _scene(make_api, conn, fresh_user)
    _set_status(test_database_url, intent_id, "FULFILLING")
    assert _stored(conn, intent_id)[0] == "FULFILLING", "mandate was not moved to FULFILLING"

    r = api.post(f"/intents/{intent_id}/run", headers=_as(user_id))

    runs = _count(conn, "runs", intent_id)
    assert (r.status_code, _reasons(r), runs) == (409, ["not_allowed"], 0), (
        "/run on a FULFILLING mandate was not refused not_allowed"
    )
