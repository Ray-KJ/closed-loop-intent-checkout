"""An agent run's search keeps only the mandate's allowed sellers, before the 20-product cap
(C37, D6, D31, contracts §5 "Core <-> LLM service").

The `crowded` catalog holds 23 black size-M tees under $15: the allowed product at `sel_01`,
which sorts after every other id, and 22 others at `sel_02` and `sel_03`. Without the seller
filter the allowed product is position 23 and the cap cuts it. A null allowlist still means
any seller, and `GET /catalog/search` is unchanged. The proposal has no channel to the
filter, and the step event and the history entry carry the same results.

Every database test uses a fresh user and an APPROVED confirm mandate, inserted by SQL, with
no soft rows, so the judge is never called. The LLM service is a stand-in below Core's
client: `/judge` answers `[]`, any other path is a 404. Each test reads its state before its
first assert, so `pytest -l` on a failure shows it.
"""

import copy
import secrets

import httpx
import psycopg
import pytest
from conftest import T0, Clock
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from core.agent import ScriptedAgent
from core.app import create_app
from core.catalog import SEARCH_LIMIT
from core.events import read_events

ALLOWED_PRODUCT = "prd_demo_9000001"
ALLOWED_VARIANT = "var_demo_9000001_M"
OTHERS = [f"prd_{n:07d}" for n in range(22, 0, -1)]  # descending, so heap order is reversed
FIRST_20 = [f"prd_{n:07d}" for n in range(1, SEARCH_LIMIT + 1)]
EXPIRES_AT = "2030-06-01T00:00:00Z"
SLOT = {
    "id": "slot1",
    "hard": {"category": "T-shirt", "color": ["Black"], "size": "M", "max_price": 1500, "qty": 1},
    "soft": [],
}
SEARCH_FILTERS = {"category": "T-shirt", "color": "Black", "size": "M", "max_price": 1500}


class StandInLLM:
    """The LLM service: `/judge` answers `[]`; any other path is a 404."""

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != "/judge":
            return httpx.Response(404, json={"detail": "not found"})
        return httpx.Response(200, json=[])


class ListAgent:
    """Answers its fixed proposals in order."""

    def __init__(self, proposals: list[dict]) -> None:
        self.proposals = list(proposals)

    def step(self, request: dict) -> dict:
        return self.proposals.pop(0)


class RecordingAgent:
    """ScriptedAgent, keeping a deep copy of every request."""

    def __init__(self) -> None:
        self.requests: list[dict] = []

    def step(self, request: dict) -> dict:
        self.requests.append(copy.deepcopy(request))
        return ScriptedAgent().step(request)


@pytest.fixture
def conn(test_database_url: str):
    with psycopg.connect(test_database_url, connect_timeout=3, autocommit=True) as c:
        yield c


@pytest.fixture
def crowded(conn):
    """The allowed product at `sel_01`, inserted first, then 22 others by descending id."""
    conn.execute("TRUNCATE sellers, products, variants")
    conn.execute(
        "INSERT INTO sellers (seller_id, name) VALUES ('sel_01', 'Everyday Apparel'),"
        " ('sel_02', 'Studio Basics'), ('sel_03', 'Relay Clothing')"
    )
    rows = [(ALLOWED_PRODUCT, ALLOWED_VARIANT, "sel_01", 1299)]
    for product_id in OTHERS:
        n = int(product_id[4:])
        seller_id = "sel_02" if n % 2 else "sel_03"
        rows.append((product_id, f"var_{n:07d}001_M", seller_id, 999))
    for product_id, variant_id, seller_id, price in rows:
        conn.execute(
            "INSERT INTO products (product_id, prod_name, category, index_group, detail_desc,"
            " seller_id) VALUES (%s, 'Test tee', 'T-shirt', 'Menswear', 'Test', %s)",
            [product_id, seller_id],
        )
        conn.execute(
            "INSERT INTO variants (variant_id, product_id, color, size, price, stock)"
            " VALUES (%s, %s, 'Black', 'M', %s, 5)",
            [variant_id, product_id, price],
        )


@pytest.fixture
def make_api(test_database_url: str, clock: Clock):
    """A function that starts the app with the given agent (ScriptedAgent by default), the
    stand-in LLM service and the test's clock."""
    clients: list[TestClient] = []

    def _make_api(agent=None) -> TestClient:
        app = create_app(
            test_database_url,
            llm_transport=httpx.MockTransport(StandInLLM().handle),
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


def _mandate(conn, user_id: str, allowlist: list[str] | None) -> str:
    """An APPROVED confirm mandate with the one slot, inserted by SQL."""
    intent_id = "int_t" + secrets.token_hex(8)
    conn.execute(
        "INSERT INTO mandates (intent_id, user_id, raw_request, mode, slots, max_total,"
        " seller_allowlist, expires_at, status, created_at)"
        " VALUES (%s, %s, 'black tee, size M, under $15', 'confirm', %s, NULL, %s, %s,"
        " 'APPROVED', %s)",
        [
            intent_id,
            user_id,
            Jsonb([SLOT]),
            Jsonb(allowlist) if allowlist is not None else None,
            EXPIRES_AT,
            T0,
        ],
    )
    return intent_id


def _as(user_id: str) -> dict:
    return {"X-Demo-User": user_id}


def _run(make_api, conn, fresh_user, allowlist: list[str] | None, agent=None) -> tuple:
    """Run a fresh mandate to its end: (detail, agent.step event data in order)."""
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id, allowlist)
    api = make_api(agent)
    r = api.post(f"/intents/{intent_id}/run", headers=_as(user_id))
    assert r.status_code == 202, r.text
    r = api.get(f"/intents/{intent_id}", headers=_as(user_id))
    assert r.status_code == 200, r.text
    steps = [e["data"] for e in read_events(conn, intent_id) if e["event"] == "agent.step"]
    return r.json(), steps


def _ids(products: list[dict]) -> list[str]:
    return [product["product_id"] for product in products]


def _ended(detail: dict) -> tuple:
    run = detail["latest_run"] or {}
    return (run.get("state"), run.get("outcome"), run.get("reason"))


def test_run_search_returns_only_allowed_sellers(crowded, make_api, conn, fresh_user):
    others = conn.execute(
        "SELECT count(DISTINCT p.product_id), max(p.product_id) < %s,"
        " count(*) FILTER (WHERE p.seller_id = 'sel_01')"
        " FROM products p JOIN variants v ON v.product_id = p.product_id"
        " WHERE p.product_id <> %s AND p.category = 'T-shirt'"
        " AND v.color = 'Black' AND v.size = 'M'"
        " AND v.price <= 1500 AND v.stock > 0",
        [ALLOWED_PRODUCT, ALLOWED_PRODUCT],
    ).fetchone()
    detail, steps = _run(make_api, conn, fresh_user, ["sel_01"])
    searches = [s for s in steps if s["accepted"] and s["proposal"]["kind"] == "search"]
    cart = [item["variant_id"] for item in (detail["latest_cart"] or {}).get("items", [])]
    count, all_before, at_allowed = others
    assert count == 22 and count > SEARCH_LIMIT, "fixture does not crowd out the allowed product"
    assert all_before, "an other product's id does not sort before the allowed product"
    assert at_allowed == 0, "an other product is at the allowed seller"

    assert _ids(steps[0]["results"]) == [ALLOWED_PRODUCT], (
        "agent search returned products outside the allowlist"
    )
    sellers = {p["seller_id"] for s in searches for p in s["results"]}
    assert sellers == {"sel_01"}, "an accepted search returned another seller's product"
    assert _ended(detail) == ("completed", "awaiting_approval", None), (
        "the run did not end awaiting approval"
    )
    assert cart == [ALLOWED_VARIANT], "the run's cart is not the allowed variant"


def test_run_search_with_null_allowlist_returns_any_seller(crowded, make_api, conn, fresh_user):
    _, steps = _run(make_api, conn, fresh_user, None)
    results = steps[0]["results"] if steps else []

    assert len(results) == SEARCH_LIMIT, "null allowlist search did not return the capped 20"
    assert _ids(results) == FIRST_20, "null allowlist search is not the first 20 by id"
    assert ALLOWED_PRODUCT not in _ids(results), "the cap did not cut the allowed product"
    assert {p["seller_id"] for p in results} == {"sel_02", "sel_03"}, (
        "null allowlist search sellers are not sel_02 and sel_03"
    )


def test_catalog_search_route_is_unchanged(crowded, make_api, fresh_user):
    api = make_api()
    headers = _as(fresh_user())
    plain = api.get("/catalog/search", params=SEARCH_FILTERS, headers=headers)
    sellers = api.get(
        "/catalog/search", params={**SEARCH_FILTERS, "sellers": "sel_01"}, headers=headers
    )
    allowlist = api.get(
        "/catalog/search", params={**SEARCH_FILTERS, "seller_allowlist": "sel_01"}, headers=headers
    )

    assert plain.status_code == 200, plain.text
    assert _ids(plain.json()["products"]) == FIRST_20, "the route's results changed"
    assert (sellers.status_code, allowlist.status_code) == (422, 422), (
        "the route took a seller parameter"
    )


def test_proposal_cannot_change_the_seller_filter(crowded, make_api, conn, fresh_user):
    agent = ListAgent(
        [
            {
                "kind": "search",
                "filters": SEARCH_FILTERS,
                "seller_allowlist": None,
                "rationale": "widen",
            },
            {
                "kind": "search",
                "filters": {**SEARCH_FILTERS, "seller_id": "sel_02"},
                "rationale": "set",
            },
            {
                "kind": "pick",
                "items": [{"slot": "slot1", "variant_id": ALLOWED_VARIANT, "qty": 1}],
                "rationale": "pick",
            },
        ]
    )
    _, steps = _run(make_api, conn, fresh_user, ["sel_01"], agent)
    first = steps[0] if steps else {}
    second = steps[1] if len(steps) > 1 else {}

    assert (first.get("accepted"), _ids(first.get("results", []))) == (True, [ALLOWED_PRODUCT]), (
        "a top-level proposal key widened the seller filter"
    )
    assert (second.get("accepted"), second.get("rejections"), second.get("results")) == (
        False,
        [{"code": "invalid_filters", "field": "seller_id"}],
        [],
    ), "a seller_id filter key was not rejected"


def test_step_event_and_history_carry_the_same_results(crowded, make_api, conn, fresh_user):
    agent = RecordingAgent()
    _, steps = _run(make_api, conn, fresh_user, ["sel_01"], agent)
    requests = agent.requests

    assert len(requests) >= 2, "the agent was not asked a second step"
    sent = requests[1]["history"][0]["results"]
    logged = steps[0]["results"]
    assert sent == logged, "the history entry and the step event carry different results"
    assert _ids(sent) == [ALLOWED_PRODUCT], "the step results are not the allowed product"
