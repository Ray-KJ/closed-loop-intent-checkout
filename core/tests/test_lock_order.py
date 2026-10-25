"""The price drop's lock order against checkout and the status writers (C27, D13).

Each test races real transactions on connections made with CONNECT_KWARGS, so they run at
the app's isolation level. Every wait is a condition, not a sleep: `_wait` polls
`pg_blocking_pids` from an observer connection until the named backend is blocked by the
named one (5 s deadline). Each call under test runs in its own thread, on a connection
opened before the thread starts, and is joined with a 10 s deadline. No test depends on
which transaction Postgres picks to abort.

"A watching mandate" is an APPROVED autonomous mandate with one Trousers slot (max_price
20000) on a fresh variant at 5000, a recorded pass cart (so `checkout_hash` is set), and a
run started by `start_run(trigger="user")` and ended `no_match`. Every drop lowers that
variant to 4000.
"""

import secrets
import threading
import time
from collections.abc import Callable

import psycopg
import pytest
from checkout_helpers import (
    EXPIRES_AT,
    add_seller,
    add_variant,
    count,
    fund,
    insert_mandate,
    record,
    slot,
    status_of,
)
from conftest import T0
from psycopg.errors import DeadlockDetected
from psycopg.types.json import Jsonb

from core.checkout import checkout
from core.checkout_gate import TERMINAL_STATES, CheckoutRejected, Reason
from core.db import CONNECT_KWARGS
from core.price_trigger import set_variant_price
from core.runs import complete_run, start_run

DROP_TO = 4000
_BLOCKED_BY = "SELECT pg_blocking_pids(%s)"
_TUPLE_LOCKS = (
    "SELECT DISTINCT relation::regclass::text FROM pg_locks WHERE pid = %s AND locktype = 'tuple'"
)


def _connect(url: str) -> psycopg.Connection:
    return psycopg.connect(url, **CONNECT_KWARGS)


class _Call(threading.Thread):
    """One call on its own connection, run in a thread; keeps its result or its error."""

    def __init__(self, url: str, fn: Callable[[psycopg.Connection], object]) -> None:
        super().__init__(daemon=True)
        self.conn = _connect(url)
        self.pid = self.conn.info.backend_pid
        self.fn = fn
        self.result: object = None
        self.error: Exception | None = None

    def run(self) -> None:
        try:
            self.result = self.fn(self.conn)
        except Exception as e:  # noqa: BLE001
            self.error = e

    def finish(self, rule: str) -> None:
        self.join(10)
        if self.is_alive():
            pytest.fail(f"{rule}: backend {self.pid} still running after 10 s")
        self.conn.close()


def _wait(observer: psycopg.Connection, call: _Call, by: int) -> str | None:
    """Poll until `call` is blocked by backend `by` ("blocked") or has ended ("finished");
    None after 5 s."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if by in observer.execute(_BLOCKED_BY, [call.pid]).fetchone()[0]:
            return "blocked"
        if not call.is_alive():
            return "finished"
        time.sleep(0.02)
    return None


def _wait_blocked(observer: psycopg.Connection, call: _Call, by: int, rule: str) -> None:
    state = _wait(observer, call, by)
    if state == "finished":
        pytest.fail(f"{rule}: finished without being blocked by {by} (error: {call.error!r})")
    if state is None:
        pytest.fail(f"{rule}: backend {call.pid} was not blocked by {by} within 5 s")


def _watching(url: str, fresh_user, *, status: str = "APPROVED", ran: str | None = "no_match"):
    """A mandate with a Trousers slot on a fresh variant at 5000, a recorded pass cart and
    funds; its run ended `ran`, or is still running when `ran` is None.

    Returns (user_id, intent_id, variant_id, run_id).
    """
    user_id = fresh_user()
    with _connect(url) as conn:
        variant = add_variant(conn, seller_id=add_seller(conn), price=5000)
        trousers = slot("slot1")
        trousers["hard"]["category"] = variant["category"]
        intent_id = insert_mandate(conn, user_id, status=status, slots=[trousers])
        fund(conn, user_id, 50000)
        record(conn, intent_id, [{"slot": "slot1", "variant_id": variant["variant_id"], "qty": 1}])
        run_id = start_run(conn, intent_id, trigger="user", now=T0)
        if ran is not None:
            complete_run(conn, run_id, outcome=ran, now=T0)
    return user_id, intent_id, variant["variant_id"], run_id


def _drop(url: str, variant_id: str) -> _Call:
    return _Call(url, lambda c: set_variant_price(c, variant_id, DROP_TO, now=T0))


def _started(call: _Call, intent_id: str) -> bool:
    return any(s["intent_id"] == intent_id for s in call.result["started"])


def _drop_runs(conn: psycopg.Connection, intent_id: str) -> int:
    query = "SELECT count(*) FROM runs WHERE intent_id = %s AND trigger = 'price_drop'"
    return conn.execute(query, [intent_id]).fetchone()[0]


def test_drop_and_checkout_do_not_deadlock(test_database_url, fresh_user):
    rule = "drop_locks_mandates_first"
    _, intent_id, variant_id, _ = _watching(test_database_url, fresh_user)
    with _connect(test_database_url) as g, _connect(test_database_url) as observer:
        p = _drop(test_database_url, variant_id)
        c = _Call(test_database_url, lambda conn: checkout(conn, intent_id, now=T0))
        with g.transaction():
            # Parks the drop at its runs insert, after every lock it takes before it.
            g.execute("LOCK TABLE runs IN SHARE MODE")
            p.start()
            _wait_blocked(observer, p, g.info.backend_pid, rule)
            c.start()
            _wait_blocked(observer, c, p.pid, rule)
            waits_on = [r[0] for r in observer.execute(_TUPLE_LOCKS, [c.pid]).fetchall()]
        p.finish(rule)
        c.finish(rule)

        assert not isinstance(p.error, DeadlockDetected), f"{rule}: deadlock in P: {p.error}"
        assert not isinstance(c.error, DeadlockDetected), f"{rule}: deadlock in C: {c.error}"
        assert p.error is None, f"the price drop raised {p.error!r}"
        assert _started(p, intent_id), "the price drop started no run for the watching mandate"
        error = c.error
        assert isinstance(error, CheckoutRejected), f"checkout returned {c.result!r} / {error!r}"
        assert error.reason == Reason.CART_HASH_MISMATCH, error.reason
        # O3: checkout waited for the drop at the mandate, not at the variant.
        assert waits_on == ["mandates"], f"{rule}: checkout waited on {waits_on}"


def test_drop_skips_mandate_checkout_paid(test_database_url, fresh_user):
    rule = "drop_rechecks_after_lock"
    user_id, intent_id, variant_id, _ = _watching(test_database_url, fresh_user)
    with _connect(test_database_url) as g, _connect(test_database_url) as observer:
        c = _Call(test_database_url, lambda conn: checkout(conn, intent_id, now=T0))
        p = _drop(test_database_url, variant_id)
        with g.transaction():
            # Parks checkout at the wallet, holding the mandate and the variant share lock.
            g.execute("SELECT user_id FROM wallets WHERE user_id = %s FOR UPDATE", [user_id])
            c.start()
            _wait_blocked(observer, c, g.info.backend_pid, rule)
            p.start()
            _wait_blocked(observer, p, c.pid, rule)
        c.finish(rule)
        p.finish(rule)

        assert c.error is None, f"checkout raised {c.error!r}"
        assert p.error is None, f"the price drop raised {p.error!r}"
        assert not _started(p, intent_id), f"{rule}: run started on a FULFILLING mandate"
        assert _drop_runs(observer, intent_id) == 0, f"{rule}: run started on a FULFILLING mandate"
        assert status_of(observer, intent_id) == "FULFILLING"
        assert count(observer, "orders", "intent_id", intent_id) == 1


def test_drop_starts_mandate_that_began_watching(test_database_url, fresh_user):
    rule = "drop_locks_every_candidate"
    _, intent_id, variant_id, run_id = _watching(test_database_url, fresh_user, ran=None)
    with (
        _connect(test_database_url) as g,
        _connect(test_database_url) as observer,
        _connect(test_database_url) as other,
    ):
        p = _drop(test_database_url, variant_id)
        with g.transaction():
            g.execute("SELECT intent_id FROM mandates WHERE intent_id = %s FOR UPDATE", [intent_id])
            p.start()
            _wait_blocked(observer, p, g.info.backend_pid, rule)
            # Updates runs only, so G does not block it.
            complete_run(other, run_id, outcome="no_match", now=T0)
        p.finish(rule)

        assert p.error is None, f"the price drop raised {p.error!r}"
        assert _started(p, intent_id), f"{rule}: no run started for a mandate now watching"
        assert _drop_runs(observer, intent_id) == 1


@pytest.mark.parametrize("status", sorted(TERMINAL_STATES))
def test_drop_does_not_lock_terminal_mandates(test_database_url, fresh_user, status):
    rule = "drop_skips_terminal"
    _, intent_id, variant_id, _ = _watching(test_database_url, fresh_user, status=status)
    with _connect(test_database_url) as g, _connect(test_database_url) as observer:
        p = _drop(test_database_url, variant_id)
        with g.transaction():
            g.execute("SELECT intent_id FROM mandates WHERE intent_id = %s FOR UPDATE", [intent_id])
            p.start()
            state = _wait(observer, p, g.info.backend_pid)
        p.finish(rule)

        assert state != "blocked", f"{rule}: the drop waited on a {status} mandate"
        assert state == "finished", f"{rule}: the drop neither finished nor waited within 5 s"
        assert p.error is None, f"the price drop raised {p.error!r}"


def _watching_on(url: str, fresh_user, *, intent_id: str | None = None) -> str:
    """An APPROVED autonomous mandate with one Trousers slot (max_price 20000), with the
    given or a fresh intent_id, whose `user` run ended `no_match`, so it is watching; no
    cart and no funds. Returns its intent_id."""
    intent_id = intent_id or "int_t" + secrets.token_hex(8)
    trousers = slot("slot1")
    trousers["hard"]["category"] = "Trousers"
    with _connect(url) as conn:
        conn.execute(
            "INSERT INTO mandates (intent_id, user_id, raw_request, mode, slots, max_total,"
            " seller_allowlist, expires_at, status, created_at)"
            " VALUES (%s, %s, 'joggers', 'autonomous', %s, NULL, NULL, %s, 'APPROVED', %s)",
            [intent_id, fresh_user(), Jsonb([trousers]), EXPIRES_AT, T0],
        )
        run_id = start_run(conn, intent_id, trigger="user", now=T0)
        complete_run(conn, run_id, outcome="no_match", now=T0)
    return intent_id


def _started_of(call: _Call, intent_ids: list[str]) -> list[str]:
    """The intent_ids among `intent_ids` the call started a run for, in its order."""
    return [s["intent_id"] for s in call.result["started"] if s["intent_id"] in intent_ids]


def test_overlapping_drops_both_finish(test_database_url, fresh_user):
    rule = "drop 2 was blocked by drop 1's mandate locks"
    with _connect(test_database_url) as conn:
        seller_id = add_seller(conn)
        v1 = add_variant(conn, seller_id=seller_id, price=5000)["variant_id"]
        v2 = add_variant(conn, seller_id=seller_id, price=5000)["variant_id"]
    mandates = [_watching_on(test_database_url, fresh_user) for _ in range(3)]
    with _connect(test_database_url) as g, _connect(test_database_url) as observer:
        p1 = _drop(test_database_url, v1)
        p2 = _drop(test_database_url, v2)
        with g.transaction():
            # Parks drop 1 at the variant, after its FOR KEY SHARE locks on every candidate.
            g.execute("SELECT variant_id FROM variants WHERE variant_id = %s FOR UPDATE", [v1])
            p1.start()
            _wait_blocked(observer, p1, g.info.backend_pid, "drop 1 at V1")
            p2.start()
            p2.finish(rule)
        p1.finish("drop 1")
        runs = [_drop_runs(observer, intent_id) for intent_id in mandates]

    assert p2.error is None, f"drop 2 raised {p2.error!r}"
    assert sorted(_started_of(p2, mandates)) == sorted(mandates), rule
    assert p1.error is None, f"drop 1 raised {p1.error!r}"
    assert _started_of(p1, mandates) == [], "drop 1 started a run for a mandate already running"
    assert runs == [1, 1, 1], "a mandate does not have exactly one price_drop run"


def test_drop_starts_runs_in_creation_order(test_database_url, fresh_user):
    base = "int_t" + secrets.token_hex(7)
    inserted = [base + "c", base + "a", base + "b"]
    for intent_id in inserted:
        _watching_on(test_database_url, fresh_user, intent_id=intent_id)
    with _connect(test_database_url) as conn:
        variant_id = add_variant(conn, seller_id=add_seller(conn), price=5000)["variant_id"]
        # One statement, so the rows' physical order stays the insert order.
        conn.execute(
            "UPDATE mandates SET created_at = %s::timestamptz + CASE intent_id"
            " WHEN %s THEN interval '1 second' WHEN %s THEN interval '2 seconds'"
            " ELSE interval '3 seconds' END WHERE intent_id = ANY(%s)",
            [T0, base + "b", base + "c", inserted],
        )
        rows = conn.execute(
            "SELECT intent_id FROM mandates WHERE intent_id = ANY(%s)"
            " ORDER BY created_at, intent_id",
            [inserted],
        ).fetchall()
        created = [row[0] for row in rows]
        change = set_variant_price(conn, variant_id, DROP_TO, now=T0)

    started = [s["intent_id"] for s in change["started"] if s["intent_id"] in inserted]
    assert created != inserted and created != sorted(inserted), (
        f"setup: creation order {created} matches the insert or the id order"
    )
    assert started == created, "runs did not start in creation order"
