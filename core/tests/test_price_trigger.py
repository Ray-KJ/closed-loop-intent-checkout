"""Runs, the watching flag and the demo price control (contracts §4 "Watching", §5, D37,
D39, D40, C22).

Every test uses fresh users. "A watching mandate" is an APPROVED autonomous mandate with one
slot (category as given, max_price 6000 unless stated) whose run was started by
`start_run(trigger="user")` and ended by `complete_run(outcome="no_match")` at T0. Runs are
made and ended through core.runs on the test database; everything else goes through HTTP.
Each test variant is a fresh seller, product and variant (colour Black, size M, stock 1).
"""

import secrets
from datetime import timedelta

import psycopg
import pytest
from conftest import T0
from softauthn import SoftAuthenticator, b64url_decode
from test_intents_api import (
    _answer,
    _as,
    _create,
    _detail,
    _draft,
    _enrol,
    _is_validation_422,
    _listed,
    _mandate,
    _refused,
    _register,
    _sign,
    _slot,
)

from core.runs import RunInProgress, RunNotRunning, complete_run, fail_run, start_run

RUN_KEYS = {"run_id", "trigger", "state", "outcome", "reason", "started_at", "ended_at"}


@pytest.fixture
def conn(test_database_url: str):
    with psycopg.connect(test_database_url, connect_timeout=3, autocommit=True) as c:
        yield c


def _user(api, fresh_user) -> tuple[str, SoftAuthenticator]:
    """A fresh user with an enrolled passkey."""
    user_id = fresh_user()
    auth = SoftAuthenticator()
    _enrol(api, user_id, auth)
    return user_id, auth


def _mandate_for(
    api, fake_llm, user, *, category, max_price=6000, max_total=None, sign=True
) -> str:
    """A registered mandate with one slot, signed to APPROVED unless `sign` is False."""
    user_id, auth = user
    r = _create(
        api,
        fake_llm,
        user_id,
        slots=[_slot(category=category, max_price=max_price)],
        max_total=max_total,
    )
    assert r.status_code == 201, r.text
    intent_id = r.json()["intent_id"]
    challenge = b64url_decode(_register(api, user_id, intent_id)["challenge"])
    if sign:
        signed = _sign(api, user_id, intent_id, auth.sign(challenge))
        assert signed.status_code == 200, signed.text
    return intent_id


def _watching_mandate(api, fake_llm, conn, user, **kwargs) -> str:
    intent_id = _mandate_for(api, fake_llm, user, **kwargs)
    run_id = start_run(conn, intent_id, trigger="user", now=T0)
    complete_run(conn, run_id, outcome="no_match", now=T0)
    return intent_id


def _variant(url: str, category: str, price: int = 7000) -> tuple[str, str]:
    """A fresh seller, product of `category` and variant at `price`: (variant_id, product_id)."""
    tag = secrets.token_hex(8)
    with psycopg.connect(url, connect_timeout=3, autocommit=True) as c:
        c.execute("INSERT INTO sellers (seller_id, name) VALUES (%s, 'Test')", [f"sel_t{tag}"])
        c.execute(
            "INSERT INTO products (product_id, prod_name, category, index_group, detail_desc,"
            " seller_id) VALUES (%s, 'Test item', %s, 'Divided', 'Test', %s)",
            [f"prd_t{tag}", category, f"sel_t{tag}"],
        )
        c.execute(
            "INSERT INTO variants (variant_id, product_id, color, size, price, stock)"
            " VALUES (%s, %s, 'Black', 'M', %s, 1)",
            [f"var_t{tag}", f"prd_t{tag}", price],
        )
    return f"var_t{tag}", f"prd_t{tag}"


def _price(api, user_id: str, variant_id: str, body: dict):
    return api.post(f"/demo/variants/{variant_id}/price", headers=_as(user_id), json=body)


def _drop(api, user_id: str, variant_id: str, price: int) -> dict:
    r = _price(api, user_id, variant_id, {"price": price})
    assert r.status_code == 200, r.text
    return r.json()


# Watching


def test_no_match_run_leaves_mandate_watching(api, fake_llm, fresh_user, conn):
    user = _user(api, fresh_user)
    intent_id = _mandate_for(api, fake_llm, user, category="Trousers")
    run_id = start_run(conn, intent_id, trigger="user", now=T0)
    assert _mandate(api, user[0], intent_id)["watching"] is False

    complete_run(conn, run_id, outcome="no_match", now=T0)

    assert _mandate(api, user[0], intent_id)["watching"] is True, "no_match run not watching"
    assert _listed(api, user[0])[0]["watching"] is True, "no_match run not watching"


def test_blocked_run_keeps_watching(api, fake_llm, fresh_user, conn):
    user = _user(api, fresh_user)
    intent_id = _mandate_for(api, fake_llm, user, category="Trousers")
    run_id = start_run(conn, intent_id, trigger="user", now=T0)
    assert _mandate(api, user[0], intent_id)["watching"] is False

    complete_run(conn, run_id, outcome="blocked", now=T0)

    assert _mandate(api, user[0], intent_id)["watching"] is True, "blocked run not watching"


def test_latest_run_decides_watching(api, fake_llm, fresh_user, conn):
    user = _user(api, fresh_user)
    intent_id = _mandate_for(api, fake_llm, user, category="Trousers")
    older = start_run(conn, intent_id, trigger="user", now=T0)
    complete_run(conn, older, outcome="no_match", now=T0)
    newer = start_run(conn, intent_id, trigger="user", now=T0)
    fail_run(conn, newer, reason="internal_error", now=T0)

    detail = _detail(api, user[0], intent_id)

    assert detail["mandate"]["watching"] is False, "older run decided watching"
    assert detail["latest_run"]["run_id"] == newer


def test_awaiting_approval_run_is_not_watching(api, fake_llm, fresh_user, conn):
    user = _user(api, fresh_user)
    intent_id = _mandate_for(api, fake_llm, user, category="Trousers")
    run_id = start_run(conn, intent_id, trigger="user", now=T0)
    complete_run(conn, run_id, outcome="awaiting_approval", now=T0)

    detail = _detail(api, user[0], intent_id)

    assert detail["latest_run"]["outcome"] == "awaiting_approval"
    assert detail["mandate"]["watching"] is False, "awaiting_approval run watching"


def test_registered_mandate_is_not_watching(api, fake_llm, fresh_user, conn):
    user = _user(api, fresh_user)
    intent_id = _mandate_for(api, fake_llm, user, category="Trousers", sign=False)
    run_id = start_run(conn, intent_id, trigger="user", now=T0)
    complete_run(conn, run_id, outcome="no_match", now=T0)

    mandate = _mandate(api, user[0], intent_id)

    assert mandate["status"] == "REGISTERED"
    assert mandate["expired"] is False
    assert mandate["watching"] is False, "REGISTERED mandate watching"


def test_expired_mandate_is_not_watching(api, fake_llm, fresh_user, conn, clock):
    user = _user(api, fresh_user)
    intent_id = _watching_mandate(api, fake_llm, conn, user, category="Trousers")
    assert _mandate(api, user[0], intent_id)["watching"] is True

    clock.now = T0 + timedelta(hours=24)
    mandate = _mandate(api, user[0], intent_id)

    assert mandate["status"] == "APPROVED"
    assert mandate["expired"] is True
    assert mandate["watching"] is False, "expired mandate watching"


# Runs


def test_second_running_run_is_refused(api, fake_llm, fresh_user, conn):
    intent_id = _draft(api, fake_llm, fresh_user())
    assert start_run(conn, intent_id, trigger="user", now=T0).startswith("run_")

    with pytest.raises(RunInProgress):
        start_run(conn, intent_id, trigger="user", now=T0)


def test_ending_a_run_twice_is_refused(api, fake_llm, fresh_user, conn):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)
    run_id = start_run(conn, intent_id, trigger="user", now=T0)
    complete_run(conn, run_id, outcome="no_match", now=T0)
    assert _detail(api, user_id, intent_id)["latest_run"]["state"] == "completed"

    with pytest.raises(RunNotRunning):
        complete_run(conn, run_id, outcome="no_match", now=T0)


def test_run_shape_refuses_reason_outside_contract(api, fake_llm, fresh_user, conn):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)
    run_id = start_run(conn, intent_id, trigger="user", now=T0)
    assert _detail(api, user_id, intent_id)["latest_run"]["state"] == "running"

    with pytest.raises(psycopg.errors.CheckViolation):
        complete_run(conn, run_id, outcome="checkout_failed", reason=None, now=T0)


def test_completed_run_shape_in_detail(api, fake_llm, fresh_user, conn):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)
    run_id = start_run(conn, intent_id, trigger="user", now=T0)
    complete_run(
        conn,
        run_id,
        outcome="checkout_failed",
        reason="insufficient_funds",
        now=T0 + timedelta(minutes=5),
    )

    run = _detail(api, user_id, intent_id)["latest_run"]

    assert set(run) == RUN_KEYS
    assert run == {
        "run_id": run_id,
        "trigger": "user",
        "state": "completed",
        "outcome": "checkout_failed",
        "reason": "insufficient_funds",
        "started_at": "2030-01-01T00:00:00Z",
        "ended_at": "2030-01-01T00:05:00Z",
    }


def test_failed_run_shape_in_detail(api, fake_llm, fresh_user, conn):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)
    run_id = start_run(conn, intent_id, trigger="user", now=T0)
    fail_run(conn, run_id, reason="llm_unavailable", now=T0)

    run = _detail(api, user_id, intent_id)["latest_run"]

    assert run["run_id"] == run_id
    assert run["state"] == "failed"
    assert run["outcome"] is None
    assert run["reason"] == "llm_unavailable"
    assert run["ended_at"] is not None


# POST /demo/variants/{variant_id}/price


def test_drop_starts_run_for_watching_mandate(api, fake_llm, fresh_user, conn, test_database_url):
    user = _user(api, fresh_user)
    intent_id = _watching_mandate(api, fake_llm, conn, user, category="Trousers")
    variant_id, product_id = _variant(test_database_url, "Trousers")
    assert _mandate(api, user[0], intent_id)["watching"] is True

    body = _drop(api, user[0], variant_id, 5000)
    detail = _detail(api, user[0], intent_id)
    run = detail["latest_run"]

    assert body == {
        "variant_id": variant_id,
        "product_id": product_id,
        "previous_price": 7000,
        "price": 5000,
        "runs_started": [{"intent_id": intent_id, "run_id": run["run_id"]}],
    }
    assert run == {
        "run_id": run["run_id"],
        "trigger": "price_drop",
        "state": "completed",
        "outcome": run["outcome"],
        "reason": run["reason"],
        "started_at": "2030-01-01T00:00:00Z",
        "ended_at": run["ended_at"],
    }
    assert run["ended_at"] is not None


def test_price_change_is_stored(api, fresh_user, test_database_url):
    user_id = fresh_user()
    variant_id, _ = _variant(test_database_url, "Trousers")
    assert _drop(api, user_id, variant_id, 5000)["previous_price"] == 7000

    body = _drop(api, user_id, variant_id, 5200)

    assert body["previous_price"] == 5000, "price not stored"


def test_rise_starts_no_run(api, fake_llm, fresh_user, conn, test_database_url):
    user = _user(api, fresh_user)
    intent_id = _watching_mandate(api, fake_llm, conn, user, category="Trousers")
    variant_id, _ = _variant(test_database_url, "Trousers", price=5000)
    before = _detail(api, user[0], intent_id)
    assert before["mandate"]["watching"] is True

    body = _drop(api, user[0], variant_id, 5500)
    after = _detail(api, user[0], intent_id)

    assert body["runs_started"] == [], "rise started a run"
    assert after["latest_run"] == before["latest_run"]
    assert after["mandate"]["watching"] is True


def test_unchanged_price_starts_no_run(api, fake_llm, fresh_user, conn, test_database_url):
    user = _user(api, fresh_user)
    intent_id = _watching_mandate(api, fake_llm, conn, user, category="Trousers")
    variant_id, _ = _variant(test_database_url, "Trousers", price=5000)

    body = _drop(api, user[0], variant_id, 5000)

    assert body["previous_price"] == body["price"] == 5000
    assert body["runs_started"] == []
    assert _mandate(api, user[0], intent_id)["watching"] is True


def test_drop_skips_other_category(api, fake_llm, fresh_user, conn, test_database_url):
    user = _user(api, fresh_user)
    intent_id = _watching_mandate(api, fake_llm, conn, user, category="T-shirt")
    variant_id, _ = _variant(test_database_url, "Trousers")

    body = _drop(api, user[0], variant_id, 5000)

    assert body["runs_started"] == [], "other category got a run"
    assert _mandate(api, user[0], intent_id)["watching"] is True


def test_drop_respects_max_price(api, fake_llm, fresh_user, conn, test_database_url):
    user = _user(api, fresh_user)
    unbounded = _watching_mandate(
        api, fake_llm, conn, user, category="Trousers", max_price=None, max_total=10000
    )
    at_price = _watching_mandate(api, fake_llm, conn, user, category="Trousers", max_price=5000)
    _watching_mandate(api, fake_llm, conn, user, category="Trousers", max_price=4999)
    variant_id, _ = _variant(test_database_url, "Trousers")

    body = _drop(api, user[0], variant_id, 5000)

    started = sorted(s["intent_id"] for s in body["runs_started"])
    assert started == sorted([unbounded, at_price]), "max_price below the new price got a run"


def test_runs_started_lists_only_callers_mandates(
    api, fake_llm, fresh_user, conn, test_database_url
):
    user_a = _user(api, fresh_user)
    user_b = _user(api, fresh_user)
    intent_a = _watching_mandate(api, fake_llm, conn, user_a, category="Trousers")
    intent_b = _watching_mandate(api, fake_llm, conn, user_b, category="Trousers")
    variant_id, _ = _variant(test_database_url, "Trousers")

    body = _drop(api, user_a[0], variant_id, 5000)

    started = [s["intent_id"] for s in body["runs_started"]]
    assert started == [intent_a], "another user's run listed"
    run_b = _detail(api, user_b[0], intent_b)["latest_run"]
    assert (run_b["trigger"], run_b["state"]) == ("price_drop", "completed")


def test_drop_skips_mandate_that_never_ran(api, fake_llm, fresh_user, test_database_url):
    user = _user(api, fresh_user)
    intent_id = _mandate_for(api, fake_llm, user, category="Trousers")
    variant_id, _ = _variant(test_database_url, "Trousers")
    assert _detail(api, user[0], intent_id)["latest_run"] is None

    body = _drop(api, user[0], variant_id, 5000)

    assert body["runs_started"] == [], "mandate that never ran got a run"
    assert _detail(api, user[0], intent_id)["latest_run"] is None


def test_drop_skips_expired_mandate(api, fake_llm, fresh_user, conn, clock, test_database_url):
    user = _user(api, fresh_user)
    intent_id = _watching_mandate(api, fake_llm, conn, user, category="Trousers")
    before = _detail(api, user[0], intent_id)
    assert before["mandate"]["watching"] is True
    variant_id, _ = _variant(test_database_url, "Trousers")

    clock.now = T0 + timedelta(hours=24)
    body = _drop(api, user[0], variant_id, 5000)

    assert body["runs_started"] == []
    run = _detail(api, user[0], intent_id)["latest_run"]
    assert run == before["latest_run"]
    assert run["outcome"] == "no_match"


def test_unknown_variant_is_404(api, fresh_user):
    r = _price(api, fresh_user(), "var_nope", {"price": 5000})

    assert _answer(r) == _refused(404, "not_found"), r.text


def test_price_out_of_range_is_422(api, fresh_user, test_database_url):
    user_id = fresh_user()
    variant_id, _ = _variant(test_database_url, "Trousers")

    for price in (0, 1000001):
        r = _price(api, user_id, variant_id, {"price": price})
        assert _is_validation_422(r), f"price {price} accepted: {r.text}"
    for price in (1, 1000000):
        r = _price(api, user_id, variant_id, {"price": price})
        assert r.status_code == 200, r.text


def test_price_must_be_integer_cents(api, fresh_user, test_database_url):
    user_id = fresh_user()
    variant_id, _ = _variant(test_database_url, "Trousers")

    for body in ({"price": "4999"}, {"price": 49.99}, {"price": 5000, "extra": 1}):
        r = _price(api, user_id, variant_id, body)
        assert _is_validation_422(r), f"price {body['price']!r} accepted: {r.text}"


# Added in revision 3


def test_completed_run_needs_outcome(api, fake_llm, fresh_user, conn):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)
    run_id = start_run(conn, intent_id, trigger="user", now=T0)
    assert _detail(api, user_id, intent_id)["latest_run"]["state"] == "running"

    with pytest.raises(psycopg.errors.CheckViolation):
        complete_run(conn, run_id, outcome=None, reason=None, now=T0)


def test_failed_run_needs_reason(api, fake_llm, fresh_user, conn):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)
    run_id = start_run(conn, intent_id, trigger="user", now=T0)
    assert _detail(api, user_id, intent_id)["latest_run"]["state"] == "running"

    with pytest.raises(psycopg.errors.CheckViolation):
        fail_run(conn, run_id, reason=None, now=T0)


def test_drop_survives_unreadable_expiry(api, fake_llm, fresh_user, conn, test_database_url):
    user_a = _user(api, fresh_user)
    intent_a = _watching_mandate(api, fake_llm, conn, user_a, category="Trousers")
    assert _mandate(api, user_a[0], intent_a)["watching"] is True
    intent_b = _draft(api, fake_llm, fresh_user())
    conn.execute("UPDATE mandates SET expires_at = 'not a time' WHERE intent_id = %s", [intent_b])
    stored = conn.execute(
        "SELECT expires_at FROM mandates WHERE intent_id = %s", [intent_b]
    ).fetchone()
    assert stored[0] == "not a time"
    variant_id, _ = _variant(test_database_url, "Trousers")

    r = _price(api, user_a[0], variant_id, {"price": 5000})

    assert r.status_code == 200, r.text
    assert [s["intent_id"] for s in r.json()["runs_started"]] == [intent_a]
