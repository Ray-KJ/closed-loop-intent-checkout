"""POST /intents/{id}/revoke over HTTP (contracts §4, §5 revoke row, D13, D16, D22, D37, Q1).

Every test builds its own users, mandates and orders and first asserts its starting state.
The race tests hold a row lock in the test's own transaction, so the order in which the
requests reach each lock is fixed, not left to timing. A rule's failing assert carries the
rule's name.
"""

import secrets
import time

import httpx
from checkout_helpers import (
    AFTER_EXPIRY,
    add_seller,
    add_variant,
    approval_body,
    as_user,
    connect,
    count,
    enrolled_actor,
    insert_mandate,
    raised,
    scenario,
    status_of,
)
from conftest import T0
from order_helpers import (
    Call,
    answer,
    balance_of,
    escrow_of,
    failing_trigger,
    held_lock,
    log_of,
    paid,
    refused,
    shipped_at_of,
    wallet_entries,
)
from psycopg.types.json import Jsonb
from test_events_stream import TIMEOUT, _has, _stream, judge, live_api  # noqa: F401

from core import checkout
from core.lifecycle import Reason, TransitionRejected

_LOCK_MANDATE = "SELECT intent_id FROM mandates WHERE intent_id = %s FOR UPDATE"
_LOCK_HOLD = "SELECT order_id FROM escrow_holds WHERE order_id = %s FOR UPDATE"
_TROUSERS = {
    "id": "slot1",
    "hard": {"category": "Trousers", "color": None, "size": None, "max_price": 6000, "qty": 1},
    "soft": [],
}


def _revoke(api, user_id: str, intent_id: str):
    return api.post(f"/intents/{intent_id}/revoke", headers=as_user(user_id))


def _ship(api, user_id: str, order_id: str):
    return api.post(f"/orders/{order_id}/ship", headers=as_user(user_id))


def _status(url: str, intent_id: str) -> str:
    with connect(url) as conn:
        return status_of(conn, intent_id)


def _fulfilling(url: str, p, funds: int = 50000) -> None:
    assert escrow_of(url, p.order_id) == "HELD"
    assert shipped_at_of(url, p.order_id) is None
    assert _status(url, p.s.intent_id) == "FULFILLING"
    assert balance_of(url, p.s.user_id) == funds - 5000


def test_revoke_before_payment_ends_revoked(api, test_database_url, fresh_user):
    user_id = fresh_user()
    with connect(test_database_url) as conn:
        mandates = {
            status: insert_mandate(conn, user_id, status=status)
            for status in ("DRAFT", "REGISTERED", "APPROVED")
        }
    assert wallet_entries(test_database_url, user_id) == 0

    for status, intent_id in mandates.items():
        assert log_of(test_database_url, intent_id) == []

        r = _revoke(api, user_id, intent_id)

        out = answer(r)
        assert out[0] == 200 and out[1]["status"] == "REVOKED", (status, out)
        assert out[1]["intent_id"] == intent_id
        assert [e[:3] for e in log_of(test_database_url, intent_id)] == [
            (status, "REVOKED", "user")
        ]
        with connect(test_database_url) as conn:
            assert count(conn, "orders", "intent_id", intent_id) == 0
    assert wallet_entries(test_database_url, user_id) == 0


def test_revoke_before_shipment_refunds_escrow(api, test_database_url, fresh_user):
    p = paid(test_database_url, fresh_user)
    _fulfilling(test_database_url, p)

    r = _revoke(api, p.s.user_id, p.s.intent_id)

    out = answer(r)
    assert out[0] == 200 and out[1]["status"] == "REVOKED", out
    refund = (escrow_of(test_database_url, p.order_id), balance_of(test_database_url, p.s.user_id))
    assert refund == ("REFUNDED", 50000), (
        f"revoke_refunds: revoke left the escrow unrefunded (escrow, wallet) = {refund}"
    )
    assert log_of(test_database_url, p.s.intent_id)[-1][:3] == ("FULFILLING", "REVOKED", "user")


def test_revoke_after_shipment_is_already_shipped(api, test_database_url, fresh_user):
    p = paid(test_database_url, fresh_user)
    _fulfilling(test_database_url, p)
    assert _ship(api, p.s.user_id, p.order_id).status_code == 200
    entries = len(log_of(test_database_url, p.s.intent_id))

    r = _revoke(api, p.s.user_id, p.s.intent_id)

    assert answer(r) == refused(409, "already_shipped"), (
        f"revoke_checks_shipped: a shipped order was revoked ({r.status_code} {r.text})"
    )
    assert _status(test_database_url, p.s.intent_id) == "FULFILLING"
    assert escrow_of(test_database_url, p.order_id) == "HELD"
    assert len(log_of(test_database_url, p.s.intent_id)) == entries


def test_revoke_of_a_finished_mandate_is_terminal_state(api, test_database_url, fresh_user):
    user_id = fresh_user()
    statuses = ("COMPLETED", "FAILED", "REVOKED", "EXPIRED")
    with connect(test_database_url) as conn:
        mandates = {s: insert_mandate(conn, user_id, status=s) for s in statuses}

    for status, intent_id in mandates.items():
        r = _revoke(api, user_id, intent_id)

        assert answer(r) == refused(409, "terminal_state"), (
            f"revoke_reraises_other_rejection: revoking a {status} mandate answered"
            f" {r.status_code} {r.text}"
        )
        assert log_of(test_database_url, intent_id) == []
        assert _status(test_database_url, intent_id) == status


def test_revoke_after_expiry_ends_expired_not_revoked(api, clock, test_database_url, fresh_user):
    user_id = fresh_user()
    with connect(test_database_url) as conn:
        intent_id = insert_mandate(conn, user_id, status="APPROVED")
    assert log_of(test_database_url, intent_id) == []
    clock.now = AFTER_EXPIRY

    r = _revoke(api, user_id, intent_id)

    out = answer(r)
    assert out[0] == 200, out
    assert out[1]["status"] == "EXPIRED", (
        f"revoke_expiry_persisted: the expiry was not stored (status {out[1]['status']})"
    )
    assert _status(test_database_url, intent_id) == "EXPIRED"
    assert log_of(test_database_url, intent_id) == [
        ("APPROVED", "EXPIRED", "platform_ops", "expired")
    ]


def test_revoke_of_another_users_mandate_is_not_found(api, test_database_url, fresh_user):
    owner, stranger = fresh_user(), fresh_user()
    with connect(test_database_url) as conn:
        approved = insert_mandate(conn, owner, status="APPROVED")
    p = paid(test_database_url, fresh_user, user_id=owner)
    _fulfilling(test_database_url, p)
    missing = answer(_revoke(api, stranger, "int_missing"))
    assert missing == refused(404, "not_found")

    for intent_id in (approved, p.s.intent_id):
        r = _revoke(api, stranger, intent_id)

        assert answer(r) == missing, (
            f"owner_only: another user's mandate was revoked ({r.status_code} {r.text})"
        )
    assert _status(test_database_url, approved) == "APPROVED"
    _fulfilling(test_database_url, p)


def test_revoke_and_ship_race_revoke_first(api, test_database_url, fresh_user):
    p = paid(test_database_url, fresh_user)
    _fulfilling(test_database_url, p)

    with held_lock(test_database_url, _LOCK_HOLD, [p.order_id]):
        revoke = Call(lambda: _revoke(api, p.s.user_id, p.s.intent_id))
        time.sleep(0.5)
        ship = Call(lambda: _ship(api, p.s.user_id, p.order_id))
        time.sleep(0.5)
        waiting = (revoke.waiting(), ship.waiting())
        assert waiting == (True, True), (
            f"order_lock: ship did not wait for revoke's order lock (waiting: {waiting})"
        )

    revoked, shipped = answer(revoke.join()), answer(ship.join())
    assert revoked[0] == 200 and revoked[1]["status"] == "REVOKED", revoked
    assert escrow_of(test_database_url, p.order_id) == "REFUNDED"
    assert shipped == refused(409, "not_held"), shipped
    assert shipped_at_of(test_database_url, p.order_id) is None


def test_revoke_and_ship_race_ship_first(api, test_database_url, fresh_user):
    p = paid(test_database_url, fresh_user)
    _fulfilling(test_database_url, p)

    with held_lock(test_database_url, _LOCK_MANDATE, [p.s.intent_id]):
        revoke = Call(lambda: _revoke(api, p.s.user_id, p.s.intent_id))
        time.sleep(0.5)
        shipped = _ship(api, p.s.user_id, p.order_id)
        assert shipped.status_code == 200, shipped.text
        assert revoke.waiting(), "revoke must wait on the mandate lock"

    assert answer(revoke.join()) == refused(409, "already_shipped")
    assert escrow_of(test_database_url, p.order_id) == "HELD"
    assert _status(test_database_url, p.s.intent_id) == "FULFILLING"


def test_revoke_and_approve_cart_race_leaves_no_payment_under_revoked(
    api, test_database_url, fresh_user
):
    actor = enrolled_actor(api, fresh_user)
    s = scenario(test_database_url, fresh_user, user_id=actor.user_id, mode="confirm", funds=20000)
    assert balance_of(test_database_url, s.user_id) == 20000
    assert _status(test_database_url, s.intent_id) == "APPROVED"
    with connect(test_database_url) as conn:
        assert count(conn, "orders", "intent_id", s.intent_id) == 0
    body = approval_body(actor, s.cart_hash)

    with held_lock(test_database_url, _LOCK_MANDATE, [s.intent_id]):
        approve = Call(
            lambda: api.post(
                f"/intents/{s.intent_id}/approve-cart", headers=as_user(s.user_id), json=body
            )
        )
        time.sleep(0.5)
        revoke = Call(lambda: _revoke(api, s.user_id, s.intent_id))
        time.sleep(0.5)

    approved, revoked = answer(approve.join()), answer(revoke.join())
    assert 500 not in (approved[0], revoked[0]), (approved, revoked)
    with connect(test_database_url) as conn:
        order = conn.execute(
            "SELECT order_id FROM orders WHERE intent_id = %s", [s.intent_id]
        ).fetchone()
    escrow = escrow_of(test_database_url, order[0]) if order is not None else None
    final = (
        _status(test_database_url, s.intent_id),
        escrow,
        balance_of(test_database_url, s.user_id),
    )
    assert final[0] == "REVOKED" and final[1] in (None, "REFUNDED") and final[2] == 20000, (
        f"revoke_locks_mandate: revoke left a payment under REVOKED (status, escrow, wallet)"
        f" = {final}"
    )


def test_revoke_moves_refund_and_status_together(api, test_database_url, fresh_user):
    p = paid(test_database_url, fresh_user)
    _fulfilling(test_database_url, p)
    points = [
        ("mandate_log", "intent_id", p.s.intent_id),
        ("ledger_transfers", "order_id", p.order_id),
    ]

    for table, column, value in points:
        with failing_trigger(test_database_url, table, column, value):
            r = _revoke(api, p.s.user_id, p.s.intent_id)

        assert r.status_code == 500, f"a failing {table} insert did not fail revoke ({r.text})"
        _fulfilling(test_database_url, p)

    r = _revoke(api, p.s.user_id, p.s.intent_id)

    out = answer(r)
    assert out[0] == 200 and out[1]["status"] == "REVOKED", out


def _watching(conn, user_id: str) -> str:
    """An APPROVED mandate with a Trousers slot whose one run ended `blocked`, with the run's
    two events, inserted by SQL."""
    intent_id = insert_mandate(conn, user_id, slots=[_TROUSERS])
    run_id = "run_t" + secrets.token_hex(8)
    conn.execute(
        "INSERT INTO runs (run_id, intent_id, trigger, state, outcome, reason, started_at,"
        " ended_at) VALUES (%s, %s, 'user', 'completed', 'blocked', NULL, %s, %s)",
        [run_id, intent_id, T0, T0],
    )
    for event in ("run.started", "run.completed"):
        conn.execute(
            "INSERT INTO run_events (intent_id, run_id, event, data, at)"
            " VALUES (%s, %s, %s, %s, %s)",
            [intent_id, run_id, event, Jsonb({"run_id": run_id}), T0],
        )
    return intent_id


def _runs(conn, intent_id: str) -> int:
    return count(conn, "runs", "intent_id", intent_id)


def test_revoked_watching_mandate_gets_no_price_drop_run_and_its_stream_closes(
    live_api,  # noqa: F811
    test_database_url,
    fresh_user,
):
    live = live_api()
    user_id = fresh_user()
    with connect(test_database_url) as conn:
        first, second = _watching(conn, user_id), _watching(conn, user_id)
        assert (_runs(conn, first), _runs(conn, second)) == (1, 1)
    for intent_id in (first, second):
        r = httpx.get(
            f"{live.base_url}/intents/{intent_id}", headers=as_user(user_id), timeout=TIMEOUT
        )
        assert r.status_code == 200 and r.json()["mandate"]["watching"] is True, r.text

    with _stream(live, first, user_id) as s:
        s.read(5, until=_has("run.completed"))
        assert _has("run.completed")(s), "the stream did not replay run.completed"
        r = httpx.post(
            f"{live.base_url}/intents/{first}/revoke", headers=as_user(user_id), timeout=TIMEOUT
        )
        assert r.status_code == 200 and r.json()["status"] == "REVOKED", r.text
        s.read(3)
        assert s.ended, "the revoked mandate's stream did not close within 3 s"

    with connect(test_database_url) as conn:
        variant = add_variant(conn, seller_id=add_seller(conn), price=5000)
    drop = httpx.post(
        f"{live.base_url}/demo/variants/{variant['variant_id']}/price",
        headers=as_user(user_id),
        json={"price": 4000},
        timeout=TIMEOUT,
    )
    assert drop.status_code == 200, drop.text
    assert [run["intent_id"] for run in drop.json()["runs_started"]] == [second]
    with connect(test_database_url) as conn:
        assert _runs(conn, first) == 1, "the revoked mandate got a price-drop run"


def test_revoke_during_a_run_leaves_no_checkout_possible(api, test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user)
    run_id = "run_t" + secrets.token_hex(8)
    with connect(test_database_url) as conn:
        conn.execute(
            "INSERT INTO runs (run_id, intent_id, trigger, state, started_at)"
            " VALUES (%s, %s, 'user', 'running', %s)",
            [run_id, s.intent_id, T0],
        )
        assert status_of(conn, s.intent_id) == "APPROVED"
        assert count(conn, "orders", "intent_id", s.intent_id) == 0

    r = _revoke(api, s.user_id, s.intent_id)

    out = answer(r)
    assert out[0] == 200 and out[1]["status"] == "REVOKED", out
    with connect(test_database_url) as conn:
        state = conn.execute("SELECT state FROM runs WHERE run_id = %s", [run_id]).fetchone()[0]
        assert state == "running", "revoke must leave a running run as it is (Q1)"
        e = raised(lambda: checkout.checkout(conn, s.intent_id, now=T0), TransitionRejected)
        assert e is not None and e.reason == Reason.TERMINAL_STATE, e
        assert count(conn, "orders", "intent_id", s.intent_id) == 0
        assert count(conn, "escrow_holds", "buyer_user_id", s.user_id) == 0
