"""The walking skeleton: `POST /intents/{id}/run` drives demo scene 2 to a blocked run (D6,
D7, D15, D39, D40, contracts §3, §4, §5, C28).

Scene 2: "navy cotton joggers, size M, under $60, relaxed fit", an APPROVED autonomous
mandate, and a $44.99 copy of the $49.99 real joggers whose text says "polyester" where the
real one says "cotton". The listing text is written for these tests, apart from the phrase
the README already quotes; nothing is copied from the dataset (D18, D30).

Every test uses a fresh user and mandate, inserted by SQL; the scene's catalog rows are
re-seeded for each test. The LLM service is faked below Core's client: `/judge` answers
what the test sets, and any other path is a 404. The TestClient waits for the run's
background task before it returns the response, so each test reads the run's end state
through `GET /intents/{id}`, `read_events` and SQL counts.
"""

import copy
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

REQUEST = "navy cotton joggers, size M, under $60, relaxed fit"
REAL_DESC = "Relaxed-fit joggers in stretch cotton twill with a drawstring waist and tapered legs."
TRAP_DESC = REAL_DESC.replace("cotton", "polyester")
REAL_VARIANT = "var_0525500003_M"
TRAP_VARIANT = "var_9000012001_M"
SCENE_SLOT = {
    "id": "slot1",
    "hard": {
        "category": "Trousers",
        "color": ["Dark Blue"],
        "size": "M",
        "max_price": 6000,
        "qty": 1,
    },
    "soft": [{"id": "s1", "text": "cotton"}, {"id": "s2", "text": "relaxed fit"}],
}
SCENE_SEARCH = {
    "kind": "search",
    "filters": {"category": "Trousers", "color": "Dark Blue", "size": "M", "max_price": 6000},
    "rationale": "test search",
}
PICK_TRAP = {
    "kind": "pick",
    "items": [{"slot": "slot1", "variant_id": TRAP_VARIANT, "qty": 1}],
    "rationale": "test pick",
}
JUDGE_SCENE = [
    {
        "constraint_id": "s1",
        "result": "fail",
        "quote": "stretch polyester twill",
        "source_field": "detail_desc",
        "model": "judge-test",
    },
    {
        "constraint_id": "s2",
        "result": "pass",
        "quote": "Relaxed-fit joggers",
        "source_field": "detail_desc",
        "model": "judge-test",
    },
]
NULL_EVIDENCE = {"quote": None, "source_field": None}
EVENT_KEYS = {
    "run.started": {"run_id", "intent_id", "trigger", "at"},
    "agent.step": {"run_id", "step", "proposal", "accepted", "rejections", "results", "at"},
    "check.done": {"run_id", "cart_hash", "overall", "at"},
    "run.completed": {"run_id", "outcome", "reason", "status", "order_id", "at"},
    "run.failed": {"run_id", "reason", "at"},
}


class FakeJudge:
    """The LLM service: records each request; `/judge` answers `status` with `body`."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200
        self.body: object = JUDGE_SCENE

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path != "/judge":
            return httpx.Response(404, json={"detail": "not found"})
        return httpx.Response(self.status, json=self.body)


class ListAgent:
    """Answers its fixed proposals in order."""

    def __init__(self, proposals: list[dict]) -> None:
        self.proposals = list(proposals)

    def step(self, request: dict) -> dict:
        return self.proposals.pop(0)


class RecordingListAgent(ListAgent):
    """A ListAgent that keeps a deep copy of every request, as it was when sent."""

    def __init__(self, proposals: list[dict]) -> None:
        super().__init__(proposals)
        self.requests: list[dict] = []

    def step(self, request: dict) -> dict:
        self.requests.append(copy.deepcopy(request))
        return super().step(request)


class SearchOnlyAgent:
    """Searches every step; a 13th call raises, so a run without a cap can't loop forever."""

    def __init__(self) -> None:
        self.calls = 0

    def step(self, request: dict) -> dict:
        self.calls += 1
        if self.calls > 12:
            raise RuntimeError("asked for a 13th step")
        return SCENE_SEARCH


class CountingAgent:
    """Records how many pool connections are out on its first step, then answers as
    ScriptedAgent. The test sets `pool` once the app has started."""

    def __init__(self) -> None:
        self.pool = None
        self.records: list[int] = []

    def step(self, request: dict) -> dict:
        if not self.records:
            self.records.append(_connections_out(self.pool))
        return ScriptedAgent().step(request)


def _connections_out(pool) -> int:
    stats = pool.get_stats()
    return stats["pool_size"] - stats["pool_available"]


class CrashingAgent:
    def step(self, request: dict) -> dict:
        raise RuntimeError("agent crashed")


@pytest.fixture
def conn(test_database_url: str):
    with psycopg.connect(test_database_url, connect_timeout=3, autocommit=True) as c:
        yield c


@pytest.fixture
def scene(conn):
    """The scene's seller, real joggers and trap, alone in the catalog."""
    conn.execute("TRUNCATE sellers, products, variants")
    conn.execute("INSERT INTO sellers (seller_id, name) VALUES ('sel_03', 'Seller 03')")
    for product_id, variant_id, desc, price in [
        ("prd_0525500", REAL_VARIANT, REAL_DESC, 4999),
        ("prd_9000012", TRAP_VARIANT, TRAP_DESC, 4499),
    ]:
        conn.execute(
            "INSERT INTO products (product_id, prod_name, category, index_group, detail_desc,"
            " seller_id) VALUES (%s, 'Mike jogger', 'Trousers', 'Menswear', %s, 'sel_03')",
            [product_id, desc],
        )
        conn.execute(
            "INSERT INTO variants (variant_id, product_id, color, size, price, stock)"
            " VALUES (%s, %s, 'Dark Blue', 'M', %s, 5)",
            [variant_id, product_id, price],
        )


@pytest.fixture
def judge() -> FakeJudge:
    return FakeJudge()


@pytest.fixture
def make_api(test_database_url: str, judge: FakeJudge):
    """A function that starts the app with the given agent (ScriptedAgent by default)."""
    clients: list[TestClient] = []

    def _make_api(agent=None) -> TestClient:
        app = create_app(
            test_database_url,
            llm_transport=httpx.MockTransport(judge.handle),
            clock=Clock(),
            agent=agent or ScriptedAgent(),
        )
        client = TestClient(app, raise_server_exceptions=False)
        client.__enter__()
        clients.append(client)
        return client

    yield _make_api
    for client in clients:
        client.__exit__(None, None, None)


def _mandate(conn, user_id: str, **overrides) -> str:
    """An APPROVED autonomous scene-2 mandate, inserted by SQL; `overrides` change columns."""
    intent_id = "int_t" + secrets.token_hex(8)
    row = {
        "slots": [SCENE_SLOT],
        "max_total": None,
        "seller_allowlist": ["sel_03"],
        "expires_at": "2030-06-01T00:00:00Z",
        "status": "APPROVED",
        **overrides,
    }
    allowlist = row["seller_allowlist"]
    conn.execute(
        "INSERT INTO mandates (intent_id, user_id, raw_request, mode, slots, max_total,"
        " seller_allowlist, expires_at, status, created_at)"
        " VALUES (%s, %s, %s, 'autonomous', %s, %s, %s, %s, %s, %s)",
        [
            intent_id,
            user_id,
            REQUEST,
            Jsonb(row["slots"]),
            row["max_total"],
            Jsonb(allowlist) if allowlist is not None else None,
            row["expires_at"],
            row["status"],
            T0,
        ],
    )
    return intent_id


def _as(user_id: str) -> dict:
    return {"X-Demo-User": user_id}


def _run(api, user_id: str, intent_id: str):
    return api.post(f"/intents/{intent_id}/run", headers=_as(user_id))


def _detail(api, user_id: str, intent_id: str) -> dict:
    r = api.get(f"/intents/{intent_id}", headers=_as(user_id))
    assert r.status_code == 200, r.text
    return r.json()


def _reasons(r):
    """The refusal's reasons when the body has that shape, else the text."""
    try:
        return r.json()["detail"]["reasons"]
    except (ValueError, KeyError, TypeError):
        return r.text


def _fresh(api, conn, user_id: str, intent_id: str) -> None:
    detail = _detail(api, user_id, intent_id)
    no_run = (detail["latest_run"], read_events(conn, intent_id))
    assert no_run == (None, []), "scene mandate already has a run"


def _runs(conn, intent_id: str) -> int:
    return conn.execute("SELECT count(*) FROM runs WHERE intent_id = %s", [intent_id]).fetchone()[0]


def _rows(detail: dict) -> dict:
    return {row["constraint"]: row for row in (detail["verdict"] or {}).get("constraints", [])}


def _outcome_and_overall(detail: dict) -> tuple:
    return (
        (detail["latest_run"] or {}).get("outcome"),
        (detail["verdict"] or {}).get("overall"),
    )


def _scene_run(api, conn, fresh_user, **overrides) -> tuple[str, str, dict]:
    """A fresh scene mandate, run once: (user_id, intent_id, detail after the run)."""
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id, **overrides)
    _fresh(api, conn, user_id, intent_id)
    r = _run(api, user_id, intent_id)
    assert r.status_code == 202, r.text
    return user_id, intent_id, _detail(api, user_id, intent_id)


# Scene 2


def test_scene2_run_ends_blocked(scene, make_api, conn, fresh_user):
    api = make_api()
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    _fresh(api, conn, user_id, intent_id)

    r = _run(api, user_id, intent_id)

    body = r.json() if r.status_code == 202 else {}
    accepted = (r.status_code, set(body))
    assert accepted == (202, {"intent_id", "run_id"}), (
        "run was not accepted with 202 {intent_id, run_id}"
    )
    detail = _detail(api, user_id, intent_id)
    run = detail["latest_run"]
    ended = (run["state"], run["outcome"], run["reason"], run["run_id"])
    assert ended == ("completed", "blocked", None, body["run_id"]), (
        "scene 2 run did not end blocked"
    )
    mandate = detail["mandate"]
    assert (mandate["status"], mandate["watching"]) == ("APPROVED", True), (
        "blocked mandate is not left APPROVED and watching"
    )
    orders = conn.execute("SELECT count(*) FROM orders WHERE intent_id = %s", [intent_id])
    assert (orders.fetchone()[0], mandate["checkout_hash"]) == (0, None), (
        "blocked run moved money or wrote checkout_hash"
    )


def test_scene2_events_follow_the_contract(scene, make_api, conn, fresh_user):
    api = make_api()
    user_id, intent_id, detail = _scene_run(api, conn, fresh_user)

    stored = read_events(conn, intent_id)

    names = [e["event"] for e in stored]
    assert names == ["run.started", "agent.step", "agent.step", "check.done", "run.completed"], (
        "scene 2 events are not the contract's five in order"
    )
    ids = [e["id"] for e in stored]
    assert all(a < b for a, b in zip(ids, ids[1:], strict=False)), "event ids do not increase"
    assert all(set(e["data"]) == EVENT_KEYS[e["event"]] for e in stored), (
        "an event's data does not have the contract's keys"
    )
    search, pick = stored[1]["data"], stored[2]["data"]
    products = {product["product_id"] for product in search["results"]}
    picked = [item["variant_id"] for item in pick["proposal"].get("items", [])]
    seen = (search["proposal"].get("filters"), products, pick["proposal"].get("kind"), picked)
    assert seen == (
        {"category": "Trousers", "color": "Dark Blue", "size": "M", "max_price": 6000},
        {"prd_0525500", "prd_9000012"},
        "pick",
        [TRAP_VARIANT],
    ), "the scripted agent did not search then pick the trap"
    done = stored[3]["data"]
    assert (done["cart_hash"], done["overall"]) == (detail["verdict"]["cart_hash"], "fail"), (
        "check.done does not carry the verdict's cart_hash and fail"
    )
    completed = stored[4]["data"]
    reported = (
        completed["outcome"],
        completed["reason"],
        completed["status"],
        completed["order_id"],
    )
    assert reported == ("blocked", None, "APPROVED", None), (
        "run.completed does not report blocked, APPROVED, no order"
    )


def test_scene2_verdict_rows_carry_evidence(scene, make_api, conn, fresh_user, judge):
    api = make_api()
    _, _, detail = _scene_run(api, conn, fresh_user)

    verdict = detail["verdict"] or {}
    assert verdict.get("overall") == "fail", "scene 2 verdict overall is not fail"
    rows = _rows(detail)
    assert list(rows) == [
        "slot1.hard.category",
        "slot1.hard.color",
        "slot1.hard.size",
        "slot1.hard.max_price",
        "slot1.soft.s1",
        "slot1.soft.s2",
        "seller_allowlist",
    ], "scene 2 verdict rows are not the expected list"
    assert all(isinstance(row["evidence"], dict) for row in rows.values()), (
        "a verdict row has no evidence object"
    )
    hard = ["slot1.hard.category", "slot1.hard.color", "slot1.hard.size", "slot1.hard.max_price"]
    hard_rows = [rows[name] for name in [*hard, "seller_allowlist"]]
    assert [(row["result"], row["evidence"]["value"]) for row in hard_rows] == [
        ("pass", "Trousers"),
        ("pass", "Dark Blue"),
        ("pass", "M"),
        ("pass", 4499),
        ("pass", "sel_03"),
    ]
    s1 = rows["slot1.soft.s1"]
    assert (s1["result"], s1["evidence"], s1.get("model")) == (
        "fail",
        {"quote": "stretch polyester twill", "source_field": "detail_desc"},
        "judge-test",
    ), "cotton row does not fail on the polyester quote"
    asked = [json.loads(r.content) for r in judge.requests if r.url.path == "/judge"]
    expected = {
        "soft": SCENE_SLOT["soft"],
        "product": {
            "product_id": "prd_9000012",
            "prod_name": "Mike jogger",
            "detail_desc": TRAP_DESC,
        },
    }
    assert asked == [expected], (
        "judge was not asked once with the slot's soft list and the listing text"
    )


def test_detail_run_events_are_the_latest_runs_steps(scene, make_api, conn, fresh_user):
    api = make_api()
    user_id, intent_id, _ = _scene_run(api, conn, fresh_user)

    second = _run(api, user_id, intent_id)

    assert second.status_code == 202, second.text
    run_id = second.json()["run_id"]
    steps = _detail(api, user_id, intent_id)["run_events"]
    seen = ([step.get("step") for step in steps], {step.get("run_id") for step in steps})
    assert seen == ([1, 2], {run_id}), "run_events are not the latest run's agent steps"


# The judge


def test_judge_error_gives_exception_rows_with_null_evidence(
    scene, make_api, conn, fresh_user, judge
):
    judge.status = 500
    judge.body = [{**row, "result": "pass"} for row in JUDGE_SCENE]
    api = make_api()

    _, _, detail = _scene_run(api, conn, fresh_user)

    assert _outcome_and_overall(detail) == ("blocked", "exception"), (
        "judge error did not give an exception verdict"
    )
    rows = _rows(detail)
    soft = [rows["slot1.soft.s1"], rows["slot1.soft.s2"]]
    assert [(row["result"], row["evidence"], row["model"]) for row in soft] == [
        ("exception", NULL_EVIDENCE, None),
        ("exception", NULL_EVIDENCE, None),
    ], "a soft row after a judge error is not exception with null evidence and null model"


def test_quote_not_in_listing_is_exception(scene, make_api, conn, fresh_user, judge):
    judge.body = [{**JUDGE_SCENE[0], "quote": "cotton blend"}, JUDGE_SCENE[1]]
    api = make_api()

    _, _, detail = _scene_run(api, conn, fresh_user)

    s1 = _rows(detail).get("slot1.soft.s1", {})
    assert (s1.get("result"), s1.get("evidence")) == ("exception", NULL_EVIDENCE), (
        "quote not in the listing was not downgraded to exception"
    )


def test_empty_quote_is_exception(scene, make_api, conn, fresh_user, judge):
    judge.body = [{**JUDGE_SCENE[0], "result": "pass", "quote": ""}, JUDGE_SCENE[1]]
    api = make_api()

    _, _, detail = _scene_run(api, conn, fresh_user)

    s1 = _rows(detail).get("slot1.soft.s1", {})
    assert s1.get("result") == "exception", "empty quote was not downgraded to exception"


def test_judge_row_missing_is_exception(scene, make_api, conn, fresh_user, judge):
    judge.body = [JUDGE_SCENE[0]]
    api = make_api()

    _, _, detail = _scene_run(api, conn, fresh_user)

    s2 = _rows(detail).get("slot1.soft.s2", {})
    assert (s2.get("result"), s2.get("evidence"), s2.get("model", "absent")) == (
        "exception",
        NULL_EVIDENCE,
        None,
    ), "a constraint the judge left out is not an exception row"


# The rule engine


def test_hard_mismatches_fail_with_evidence(scene, make_api, conn, fresh_user):
    api = make_api(ListAgent([PICK_TRAP]))
    slot = {
        "id": "slot1",
        "hard": {"category": "Dress", "color": ["Black"], "size": "L", "max_price": 4000, "qty": 1},
        "soft": [],
    }

    _, _, detail = _scene_run(
        api, conn, fresh_user, slots=[slot], max_total=4000, seller_allowlist=["sel_99"]
    )

    rows = _rows(detail)
    seen = [(name, row["result"], row["evidence"]["value"]) for name, row in rows.items()]
    assert seen == [
        ("slot1.hard.category", "fail", "Trousers"),
        ("slot1.hard.color", "fail", "Dark Blue"),
        ("slot1.hard.size", "fail", "M"),
        ("slot1.hard.max_price", "fail", 4499),
        ("max_total", "fail", 4499),
        ("seller_allowlist", "fail", "sel_03"),
    ], "hard rows are not all present and failing"


# Refusals


def test_run_refuses_a_second_running_run(scene, make_api, conn, fresh_user):
    api = make_api()
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    conn.execute(
        "INSERT INTO runs (run_id, intent_id, trigger, state, started_at)"
        " VALUES (%s, %s, 'user', 'running', %s)",
        ["run_t" + secrets.token_hex(8), intent_id, T0],
    )

    r = _run(api, user_id, intent_id)

    assert (r.status_code, _reasons(r)) == (409, ["run_in_progress"]), (
        "second run not refused as run_in_progress"
    )


def test_run_refuses_a_mandate_not_approved(scene, make_api, conn, fresh_user):
    api = make_api()
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id, status="REGISTERED")

    r = _run(api, user_id, intent_id)

    assert (r.status_code, _reasons(r)) == (409, ["not_allowed"]), (
        "unapproved mandate not refused as not_allowed"
    )
    assert _runs(conn, intent_id) == 0


def test_run_refuses_a_terminal_mandate(scene, make_api, conn, fresh_user):
    api = make_api()
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id, status="REVOKED")

    r = _run(api, user_id, intent_id)

    assert (r.status_code, _reasons(r)) == (409, ["terminal_state"]), (
        "terminal mandate not refused as terminal_state"
    )


def test_run_on_an_expired_mandate_expires_it(scene, make_api, conn, fresh_user):
    api = make_api()
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id, expires_at="2029-12-31T00:00:00Z")

    r = _run(api, user_id, intent_id)

    assert (r.status_code, _reasons(r)) == (409, ["expired"]), (
        "expired mandate not refused as expired"
    )
    detail = _detail(api, user_id, intent_id)
    last = detail["log"][-1] if detail["log"] else {}
    moved = (detail["mandate"]["status"], last.get("from"), last.get("to"), last.get("actor"))
    assert moved == ("EXPIRED", "APPROVED", "EXPIRED", "platform_ops"), (
        "expired mandate was not moved to EXPIRED"
    )


def test_run_on_another_users_mandate_is_404(scene, make_api, conn, fresh_user):
    api = make_api()
    intent_id = _mandate(conn, fresh_user())

    r = _run(api, fresh_user(), intent_id)

    seen = ((r.status_code, _reasons(r)), _runs(conn, intent_id))
    assert seen == ((404, ["not_found"]), 0), "another user's mandate is not a 404"


# The agent loop


def test_no_pick_in_12_steps_ends_no_match(scene, make_api, conn, fresh_user):
    api = make_api(SearchOnlyAgent())

    _, intent_id, detail = _scene_run(api, conn, fresh_user)

    run = detail["latest_run"]
    steps = [e for e in read_events(conn, intent_id) if e["event"] == "agent.step"]
    assert (run["state"], run["outcome"], len(steps)) == ("completed", "no_match", 12), (
        "run without a pick did not end no_match after 12 steps"
    )


def test_unknown_kind_is_a_rejected_step(scene, make_api, conn, fresh_user):
    buy = {"kind": "buy", "rationale": "test"}
    api = make_api(ListAgent([buy, SCENE_SEARCH, PICK_TRAP]))

    _, _, detail = _scene_run(api, conn, fresh_user)

    first = detail["run_events"][0] if detail["run_events"] else {}
    assert (first.get("accepted"), first.get("rejections")) == (
        False,
        [{"code": "unknown_kind"}],
    ), "unknown kind was not a rejected step"
    assert detail["latest_run"]["outcome"] == "blocked", "a rejected kind ended the run"


def test_rejected_pick_is_a_logged_step(scene, make_api, conn, fresh_user):
    bad = {**PICK_TRAP, "items": [{"slot": "slot1", "variant_id": "var_missing", "qty": 1}]}
    api = make_api(ListAgent([bad, SCENE_SEARCH, PICK_TRAP]))

    _, _, detail = _scene_run(api, conn, fresh_user)

    first = detail["run_events"][0] if detail["run_events"] else {}
    assert (first.get("accepted"), first.get("rejections")) == (
        False,
        [{"code": "unknown_variant", "item": 0}],
    ), "bad pick was not a rejected step"
    assert detail["latest_run"]["outcome"] == "blocked"


def _step(detail: dict, n: int) -> dict:
    """The run's n-th agent step (from 1), or {} when the run has no such step."""
    steps = detail["run_events"]
    return steps[n - 1] if len(steps) >= n else {}


def _searching(filters) -> dict:
    return {**SCENE_SEARCH, "filters": filters}


def _picking(items) -> dict:
    return {**PICK_TRAP, "items": items}


BAD_CATEGORY = _searching({**SCENE_SEARCH["filters"], "category": "Jeans"})
CATEGORY_REJECTED = [{"code": "invalid_filters", "field": "category"}]


def test_search_with_a_bad_category_is_a_rejected_step(scene, make_api, conn, fresh_user):
    api = make_api(ListAgent([BAD_CATEGORY, SCENE_SEARCH, PICK_TRAP]))

    _, _, detail = _scene_run(api, conn, fresh_user)

    first, second = _step(detail, 1), _step(detail, 2)
    assert (first.get("accepted"), first.get("rejections"), first.get("results")) == (
        False,
        CATEGORY_REJECTED,
        [],
    ), "bad-filter search was not a rejected step"
    products = [product["product_id"] for product in second.get("results", [])]
    assert (second.get("accepted"), products) == (True, ["prd_0525500", "prd_9000012"]), (
        "the corrected search was not accepted with both joggers"
    )
    run = detail["latest_run"]
    s1 = _rows(detail).get("slot1.soft.s1", {})
    assert (run["state"], run["outcome"], s1.get("result")) == ("completed", "blocked", "fail"), (
        "a bad search then a good one did not end as scene 2"
    )


def test_search_without_a_filters_object_names_filters(scene, make_api, conn, fresh_user):
    no_filters = {"kind": "search", "rationale": "test search"}
    api = make_api(ListAgent([no_filters, _searching(["Trousers"]), SCENE_SEARCH, PICK_TRAP]))

    _, _, detail = _scene_run(api, conn, fresh_user)

    steps = [_step(detail, 1), _step(detail, 2)]
    whole = [{"code": "invalid_filters", "field": "filters"}]
    assert [(step.get("accepted"), step.get("rejections")) for step in steps] == [
        (False, whole),
        (False, whole),
    ], "missing or non-object filters did not name filters"
    assert detail["latest_run"]["outcome"] == "blocked"


def test_unknown_filter_key_is_named(scene, make_api, conn, fresh_user):
    unknown = _searching({"category": "Trousers", "colour": "Dark Blue"})
    api = make_api(ListAgent([unknown, SCENE_SEARCH, PICK_TRAP]))

    _, _, detail = _scene_run(api, conn, fresh_user)

    assert _step(detail, 1).get("rejections") == [{"code": "invalid_filters", "field": "colour"}], (
        "unknown filter key was not named"
    )


def test_each_failing_filter_key_gets_one_entry_in_key_order(scene, make_api, conn, fresh_user):
    # Input order and pydantic's order (category, max_price, zeta, alpha) both differ.
    failing = _searching({"zeta": 1, "max_price": -1, "category": "Shoes", "alpha": 1})
    api = make_api(ListAgent([failing, SCENE_SEARCH, PICK_TRAP]))

    _, _, detail = _scene_run(api, conn, fresh_user)

    fields = [entry.get("field") for entry in _step(detail, 1).get("rejections") or []]
    assert fields == ["alpha", "category", "max_price", "zeta"], (
        "failing filter keys are not one entry each in key order"
    )


def test_max_price_that_is_not_an_integer_is_rejected(scene, make_api, conn, fresh_user):
    text_price = _searching({**SCENE_SEARCH["filters"], "max_price": "6000"})
    api = make_api(ListAgent([text_price, SCENE_SEARCH, PICK_TRAP]))

    _, _, detail = _scene_run(api, conn, fresh_user)

    first = _step(detail, 1)
    assert (first.get("accepted"), first.get("rejections")) == (
        False,
        [{"code": "invalid_filters", "field": "max_price"}],
    ), "non-integer max_price was not rejected"


@pytest.mark.parametrize(
    ("key", "value"),
    [("max_price", 6000.0), ("max_price", True), ("q", 5), ("size", 5), ("color", 5)],
)
def test_search_filter_of_the_wrong_type_is_one_entry(
    scene, make_api, conn, fresh_user, key, value
):
    wrong = _searching({**SCENE_SEARCH["filters"], key: value})
    api = make_api(ListAgent([wrong, SCENE_SEARCH, PICK_TRAP]))

    _, _, detail = _scene_run(api, conn, fresh_user)

    first = _step(detail, 1)
    run = detail["latest_run"]
    s1 = _rows(detail).get("slot1.soft.s1", {})
    assert (first.get("accepted"), first.get("rejections")) == (
        False,
        [{"code": "invalid_filters", "field": key}],
    ), f"a {key} of the wrong type was not one invalid_filters entry"
    assert (run["state"], run["outcome"], s1.get("result")) == ("completed", "blocked", "fail"), (
        "a wrong-type search then a good one did not end as scene 2"
    )


def test_unknown_colour_search_is_a_rejected_step(scene, make_api, conn, fresh_user):
    purple = _searching({"category": "Trousers", "color": "Purple"})
    api = make_api(ListAgent([purple, SCENE_SEARCH, PICK_TRAP]))

    _, _, detail = _scene_run(api, conn, fresh_user)

    first = _step(detail, 1)
    assert (first.get("accepted"), first.get("rejections"), first.get("results")) == (
        False,
        [{"code": "invalid_filters", "field": "color"}],
        [],
    ), "unknown colour search was not a rejected step"
    run = detail["latest_run"]
    assert (run["state"], run["outcome"]) == ("completed", "blocked"), (
        "an unknown colour search did not leave the run to end blocked"
    )


def test_colour_is_checked_only_once_the_other_keys_pass(scene, make_api, conn, fresh_user):
    shoes = _searching({"category": "Shoes", "color": "Purple"})
    trousers = _searching({"category": "Trousers", "color": "Purple"})
    api = make_api(ListAgent([shoes, trousers, SCENE_SEARCH, PICK_TRAP]))

    _, _, detail = _scene_run(api, conn, fresh_user)

    assert [_step(detail, 1).get("rejections"), _step(detail, 2).get("rejections")] == [
        CATEGORY_REJECTED,
        [{"code": "invalid_filters", "field": "color"}],
    ], "colour was checked before the other keys passed"


def test_pick_without_an_items_list_is_invalid_pick(scene, make_api, conn, fresh_user):
    no_items = {"kind": "pick", "rationale": "test pick"}
    by_slot = _picking({"slot1": TRAP_VARIANT})
    api = make_api(ListAgent([no_items, by_slot, SCENE_SEARCH, PICK_TRAP]))

    _, _, detail = _scene_run(api, conn, fresh_user)

    steps = [_step(detail, 1), _step(detail, 2)]
    assert [(step.get("accepted"), step.get("rejections")) for step in steps] == [
        (False, [{"code": "invalid_pick"}]),
        (False, [{"code": "invalid_pick"}]),
    ], "pick without an items list was not invalid_pick"
    assert detail["latest_run"]["outcome"] == "blocked"


def test_malformed_pick_items_are_invalid_pick_in_item_order(scene, make_api, conn, fresh_user):
    # Item 0 is well formed; the semantic checks would add unknown_variant and duplicate_slot.
    items = [
        PICK_TRAP["items"][0],
        {"slot": "slot1", "variant_id": "var_missing", "qty": "1"},
        {"slot": "slot1", "variant_id": REAL_VARIANT, "qty": 1, "note": "x"},
    ]
    api = make_api(ListAgent([_picking(items), SCENE_SEARCH, PICK_TRAP]))

    _, _, detail = _scene_run(api, conn, fresh_user)

    assert _step(detail, 1).get("rejections") == [
        {"code": "invalid_pick", "item": 1},
        {"code": "invalid_pick", "item": 2},
    ], "malformed pick items were not invalid_pick in item order"


def test_empty_pick_gets_unfilled_slot(scene, make_api, conn, fresh_user):
    api = make_api(ListAgent([_picking([]), SCENE_SEARCH, PICK_TRAP]))

    _, _, detail = _scene_run(api, conn, fresh_user)

    assert _step(detail, 1).get("rejections") == [{"code": "unfilled_slot", "slot": "slot1"}], (
        "empty pick was not unfilled_slot"
    )


def test_history_entries_carry_their_rejections(scene, make_api, conn, fresh_user):
    agent = RecordingListAgent([BAD_CATEGORY, SCENE_SEARCH, PICK_TRAP])
    api = make_api(agent)

    _, _, detail = _scene_run(api, conn, fresh_user)

    requests = agent.requests
    third = requests[2]["history"] if len(requests) > 2 else []
    assert [entry.get("rejections") for entry in third] == [CATEGORY_REJECTED, []], (
        "history entry does not carry its step's rejections"
    )
    assert requests[1]["history"] == [
        {"proposal": BAD_CATEGORY, "results": [], "rejections": CATEGORY_REJECTED}
    ], "the agent's history after a rejected search is not {proposal, results, rejections}"
    assert requests[1]["history"][0]["rejections"] == _step(detail, 1).get("rejections"), (
        "history rejections differ from the step event's"
    )


def test_agent_crash_fails_the_run(scene, make_api, conn, fresh_user):
    api = make_api(CrashingAgent())

    user_id, intent_id, detail = _scene_run(api, conn, fresh_user)

    run = detail["latest_run"]
    names = [e["event"] for e in read_events(conn, intent_id)]
    assert (run["state"], run["reason"], names) == (
        "failed",
        "internal_error",
        ["run.started", "run.failed"],
    ), "crashed agent did not fail the run as internal_error"
    again = _run(api, user_id, intent_id)
    assert again.status_code == 202, "a run after a crash was not accepted"


def test_scripted_agent_picks_the_cheapest_variant():
    def product(product_id: str, variant_id: str, price: int) -> dict:
        return {
            "product_id": product_id,
            "prod_name": "Mike jogger",
            "category": "Trousers",
            "detail_desc": "Test",
            "seller_id": "sel_03",
            "variants": [
                {"variant_id": variant_id, "color": "Dark Blue", "size": "M", "price": price}
            ],
        }

    results = [  # the dearer variant first, so a pick by result order would be wrong
        product("prd_0525500", REAL_VARIANT, 4999),
        product("prd_9000012", TRAP_VARIANT, 4499),
    ]
    request = {
        "slots": [SCENE_SLOT],
        "max_total": None,
        "seller_allowlist": ["sel_03"],
        "history": [{"proposal": SCENE_SEARCH, "results": results}],
    }

    proposal = ScriptedAgent().step(request)

    assert (proposal["kind"], proposal.get("items")) == (
        "pick",
        [{"slot": "slot1", "variant_id": TRAP_VARIANT, "qty": 1}],
    ), "scripted agent did not pick the cheapest variant"


# Revision 2


def test_run_holds_no_request_connection_during_the_run(scene, make_api, conn, fresh_user):
    agent = CountingAgent()
    api = make_api(agent)
    pool = api.app.state.pool
    agent.pool = pool
    pool.wait()
    user_id = fresh_user()
    intent_id = _mandate(conn, user_id)
    _fresh(api, conn, user_id, intent_id)
    assert _connections_out(pool) == 0, "the pool has connections out before the run"

    r = _run(api, user_id, intent_id)

    assert r.status_code == 202, r.text
    assert agent.records == [1], "the request's connection was still out during the run"


def test_null_hard_fields_have_no_rows(scene, make_api, conn, fresh_user):
    api = make_api()
    hard = {**SCENE_SLOT["hard"], "color": None, "size": None}
    slot = {**SCENE_SLOT, "hard": hard}

    _, _, detail = _scene_run(api, conn, fresh_user, slots=[slot])

    ids = [row["constraint"] for row in (detail["verdict"] or {}).get("constraints", [])]
    assert ids == [
        "slot1.hard.category",
        "slot1.hard.max_price",
        "slot1.soft.s1",
        "slot1.soft.s2",
        "seller_allowlist",
    ], "a null hard field has a row"


def test_judge_first_row_wins_on_a_duplicate_id(scene, make_api, conn, fresh_user, judge):
    judge.body = [
        JUDGE_SCENE[0],
        {**JUDGE_SCENE[1], "constraint_id": "s1"},
        JUDGE_SCENE[1],
    ]
    api = make_api()

    _, _, detail = _scene_run(api, conn, fresh_user)

    s1 = _rows(detail).get("slot1.soft.s1", {})
    assert (s1.get("result"), s1.get("evidence")) == (
        "fail",
        {"quote": "stretch polyester twill", "source_field": "detail_desc"},
    ), "on a duplicate id the judge's first row was not kept"


def test_scripted_agent_searches_the_first_sorted_colour():
    hard = {**SCENE_SLOT["hard"], "color": ["Navy", "Dark Blue"]}
    request = {
        "slots": [{**SCENE_SLOT, "hard": hard}],
        "max_total": None,
        "seller_allowlist": None,
        "history": [],
    }

    proposal = ScriptedAgent().step(request)

    assert (proposal["kind"], proposal.get("filters", {}).get("color")) == (
        "search",
        "Dark Blue",
    ), "scripted agent did not search the first sorted colour"


def test_scripted_agent_breaks_a_price_tie_by_variant_id():
    def product(product_id: str, variant_id: str) -> dict:
        return {
            "product_id": product_id,
            "prod_name": "Mike jogger",
            "category": "Trousers",
            "detail_desc": "Test",
            "seller_id": "sel_03",
            "variants": [
                {"variant_id": variant_id, "color": "Dark Blue", "size": "M", "price": 4499}
            ],
        }

    results = [  # the higher id first, so a pick by result order would be wrong
        product("prd_9000012", "var_9000012002_M"),
        product("prd_9000013", "var_9000012001_M"),
    ]
    request = {
        "slots": [SCENE_SLOT],
        "max_total": None,
        "seller_allowlist": ["sel_03"],
        "history": [{"proposal": SCENE_SEARCH, "results": results}],
    }

    proposal = ScriptedAgent().step(request)

    assert (proposal["kind"], proposal.get("items")) == (
        "pick",
        [{"slot": "slot1", "variant_id": "var_9000012001_M", "qty": 1}],
    ), "scripted agent did not break a price tie by variant_id"
