"""Wallet, ledger and escrow (D4, D11, D12, D13, contracts §6, brief Q1-Q5).

Connections are autocommit (CONNECT_KWARGS), so every movement runs inside an explicit
`with conn.transaction():`, as checkout will. Every test uses fresh ids with a random suffix
and first asserts its wallets are empty and its orders unheld, so no test can pass on
leftovers. `escrow` is one shared account, so tests measure it as a change.
"""

import inspect
import threading
import time
from uuid import uuid4

import psycopg
import pytest
from psycopg.errors import RaiseException, UniqueViolation

from core.db import CONNECT_KWARGS, NotInTransactionError
from core.payment import (
    ESCROW,
    PaymentRejected,
    Reason,
    balance,
    credit_wallet,
    escrow_status,
    hold,
    refund,
    release,
    seed_wallet,
    seller_account,
    wallet_account,
    wallet_balance,
)


@pytest.fixture
def connect(test_database_url):
    """Opens autocommit connections to the test database; closes them all at teardown."""
    opened = []

    def _connect() -> psycopg.Connection:
        conn = psycopg.connect(test_database_url, **CONNECT_KWARGS)
        opened.append(conn)
        return conn

    yield _connect
    for conn in opened:
        conn.close()


@pytest.fixture
def conn(connect):
    return connect()


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:8]}"


def _entries(conn, transfer_id: int) -> list[tuple[str, int]]:
    return conn.execute(
        "SELECT account, amount FROM ledger_entries WHERE transfer_id = %s ORDER BY amount",
        [transfer_id],
    ).fetchall()


def _count(conn, query: str, params: list) -> int:
    return conn.execute(query, params).fetchone()[0]


def _keyed(conn, key: str) -> int:
    return _count(conn, "SELECT count(*) FROM ledger_transfers WHERE idempotency_key = %s", [key])


def _sum_wallet(conn, user_id: str) -> int:
    return _count(
        conn,
        "SELECT coalesce(sum(amount), 0) FROM ledger_entries WHERE account = %s",
        [f"wallet:{user_id}"],
    )


def _credit(conn, user_id: str, amount: int) -> int:
    with conn.transaction():
        return credit_wallet(conn, user_id, amount, idempotency_key=_id("key"))


def _hold(conn, order_id: str, user_id: str, seller_id: str, amount: int) -> int:
    with conn.transaction():
        return hold(
            conn, order_id=order_id, buyer_user_id=user_id, seller_id=seller_id, amount=amount
        )


def _settle(conn, fn, order_id: str) -> int:
    with conn.transaction():
        return fn(conn, order_id)


def test_every_movement_writes_entries_that_sum_to_zero(conn):
    buyer, seller = _id("usr"), _id("sel")
    a, b = _id("ord"), _id("ord")
    buyer_acct, seller_acct = wallet_account(buyer), seller_account(seller)
    assert (
        _count(
            conn,
            "SELECT count(*) FROM ledger_entries WHERE account IN (%s, %s)",
            [buyer_acct, seller_acct],
        )
        == 0
    )

    def check(transfer_id, source, destination, amount):
        # Checked right after each movement, so a missing leg shows on the first transfer.
        entries = _entries(conn, transfer_id)
        assert len(entries) == 2, (transfer_id, entries)
        assert sum(e[1] for e in entries) == 0
        assert entries == [(source, -amount), (destination, amount)]

    with conn.transaction():
        credit = credit_wallet(conn, buyer, 10000, idempotency_key=_id("key"))
    check(credit, "stripe_in", buyer_acct, 10000)
    with conn.transaction():
        seed = seed_wallet(conn, buyer, 5000, idempotency_key=_id("key"))
    check(seed, "seed", buyer_acct, 5000)
    check(_hold(conn, a, buyer, seller, 3000), buyer_acct, ESCROW, 3000)
    check(_hold(conn, b, buyer, seller, 2000), buyer_acct, ESCROW, 2000)
    check(_settle(conn, release, a), ESCROW, seller_acct, 3000)
    check(_settle(conn, refund, b), ESCROW, buyer_acct, 2000)

    assert _count(conn, "SELECT coalesce(sum(amount), 0) FROM ledger_entries", []) == 0


def test_wallet_balance_is_the_sum_of_its_entries(conn):
    user, other, seller = _id("usr"), _id("usr"), _id("sel")
    a, b = _id("ord"), _id("ord")
    assert wallet_balance(conn, user) == 0
    assert wallet_balance(conn, other) == 0
    _credit(conn, other, 777)

    steps = [
        lambda: _credit(conn, user, 10000),
        lambda: _hold(conn, a, user, seller, 3000),
        lambda: _settle(conn, refund, a),
        lambda: _hold(conn, b, user, seller, 2500),
        lambda: _settle(conn, release, b),
    ]
    for step, expected in zip(steps, [10000, 7000, 10000, 7500, 7500], strict=True):
        step()
        assert wallet_balance(conn, user) == expected
        assert _sum_wallet(conn, user) == expected

    columns = conn.execute(
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_schema = 'public' AND table_name = 'wallets'"
    ).fetchall()
    assert {c[0] for c in columns} == {"user_id", "created_at"}


def test_same_idempotency_key_credits_once(conn):
    user = _id("usr")
    k, s = _id("key"), _id("key")
    assert wallet_balance(conn, user) == 0
    assert _keyed(conn, k) == 0
    assert _keyed(conn, s) == 0

    with conn.transaction():
        first = credit_wallet(conn, user, 5000, idempotency_key=k)
    with conn.transaction():
        second = credit_wallet(conn, user, 5000, idempotency_key=k)
    assert first == second
    assert wallet_balance(conn, user) == 5000
    assert _keyed(conn, k) == 1

    with conn.transaction():
        seed_first = seed_wallet(conn, user, 3000, idempotency_key=s)
    with conn.transaction():
        seed_second = seed_wallet(conn, user, 3000, idempotency_key=s)
    assert seed_first == seed_second
    assert wallet_balance(conn, user) == 8000
    assert _keyed(conn, s) == 1
    kind = conn.execute(
        "SELECT kind FROM ledger_transfers WHERE idempotency_key = %s", [s]
    ).fetchone()[0]
    assert kind == "seed"

    with pytest.raises(PaymentRejected) as e:
        with conn.transaction():
            credit_wallet(conn, user, 3000, idempotency_key=s)
    assert e.value.reason == Reason.IDEMPOTENCY_KEY_REUSED

    with pytest.raises(PaymentRejected) as e:
        with conn.transaction():
            credit_wallet(conn, user, 6000, idempotency_key=k)
    assert e.value.reason == Reason.IDEMPOTENCY_KEY_REUSED
    assert wallet_balance(conn, user) == 8000
    assert _keyed(conn, k) == 1

    with pytest.raises(UniqueViolation):
        conn.execute(
            "INSERT INTO ledger_transfers (kind, idempotency_key) VALUES ('credit', %s)", [k]
        )


def test_hold_moves_amount_to_escrow_and_refuses_overdraft(conn):
    user, seller = _id("usr"), _id("sel")
    a, b, c = _id("ord"), _id("ord"), _id("ord")
    assert wallet_balance(conn, user) == 0
    assert escrow_status(conn, a) is None
    assert escrow_status(conn, b) is None
    assert escrow_status(conn, c) is None

    _credit(conn, user, 5000)
    e0 = balance(conn, ESCROW)

    _hold(conn, a, user, seller, 3000)
    assert wallet_balance(conn, user) == 2000
    assert balance(conn, ESCROW) == e0 + 3000
    assert escrow_status(conn, a) == "HELD"

    with pytest.raises(PaymentRejected) as e:
        _hold(conn, b, user, seller, 2001)
    assert e.value.reason == Reason.INSUFFICIENT_FUNDS
    assert wallet_balance(conn, user) == 2000
    assert balance(conn, ESCROW) == e0 + 3000
    assert escrow_status(conn, b) is None

    _hold(conn, c, user, seller, 2000)
    assert wallet_balance(conn, user) == 0


def test_release_and_refund_settle_once_never_both(conn):
    buyer, seller = _id("usr"), _id("sel")
    a, b, never = _id("ord"), _id("ord"), _id("ord")
    assert escrow_status(conn, a) is None
    assert escrow_status(conn, b) is None
    assert wallet_balance(conn, buyer) == 0
    assert balance(conn, seller_account(seller)) == 0

    _credit(conn, buyer, 10000)
    e0 = balance(conn, ESCROW)

    _hold(conn, a, buyer, seller, 4000)
    _settle(conn, release, a)
    assert balance(conn, seller_account(seller)) == 4000
    assert balance(conn, ESCROW) == e0
    assert escrow_status(conn, a) == "RELEASED"

    def balances():
        return (
            wallet_balance(conn, buyer),
            balance(conn, seller_account(seller)),
            balance(conn, ESCROW),
        )

    before = balances()
    for fn in (release, refund):
        with pytest.raises(PaymentRejected) as e:
            _settle(conn, fn, a)
        assert e.value.reason == Reason.ALREADY_SETTLED
    assert balances() == before

    pre_hold = wallet_balance(conn, buyer)
    _hold(conn, b, buyer, seller, 1500)
    _settle(conn, refund, b)
    assert wallet_balance(conn, buyer) == pre_hold
    assert escrow_status(conn, b) == "REFUNDED"
    before = balances()
    for fn in (release, refund):
        with pytest.raises(PaymentRejected) as e:
            _settle(conn, fn, b)
        assert e.value.reason == Reason.ALREADY_SETTLED
    assert balances() == before

    with pytest.raises(PaymentRejected) as e:
        _settle(conn, release, never)
    assert e.value.reason == Reason.NOT_HELD

    with pytest.raises(UniqueViolation):
        conn.execute("INSERT INTO ledger_transfers (kind, order_id) VALUES ('refund', %s)", [a])


def _wait_for_lock(observer, pid: int, timeout_s: float = 5.0) -> bool:
    """Poll pg_stat_activity until backend `pid` is waiting on a lock."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        row = observer.execute(
            "SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", [pid]
        ).fetchone()
        if row is not None and row[0] == "Lock":
            return True
        time.sleep(0.05)
    return False


def test_racing_holds_cannot_overdraw(connect):
    conn1, conn2, observer = connect(), connect(), connect()
    user, seller = _id("usr"), _id("sel")
    a, b = _id("ord"), _id("ord")
    assert wallet_balance(observer, user) == 0
    _credit(observer, user, 10000)

    errors: list[Exception] = []

    def second_hold():
        try:
            _hold(conn2, b, user, seller, 6000)
        except Exception as e:  # recorded and asserted below
            errors.append(e)

    thread = threading.Thread(target=second_hold)
    with conn1.transaction():
        hold(conn1, order_id=a, buyer_user_id=user, seller_id=seller, amount=6000)
        thread.start()
        saw_wait = _wait_for_lock(observer, conn2.info.backend_pid)
    thread.join(timeout=10)

    assert not thread.is_alive()
    assert saw_wait, "the second hold never waited on the wallet lock"
    assert len(errors) == 1
    assert isinstance(errors[0], PaymentRejected)
    assert errors[0].reason == Reason.INSUFFICIENT_FUNDS
    assert wallet_balance(observer, user) == 4000
    assert (
        _count(observer, "SELECT count(*) FROM escrow_holds WHERE buyer_user_id = %s", [user]) == 1
    )


def test_hold_takes_one_order_total(conn):
    user, seller, a = _id("usr"), _id("sel"), _id("ord")
    assert wallet_balance(conn, user) == 0
    assert escrow_status(conn, a) is None

    lines = [(2999, 2), (1999, 1)]  # (price, qty)
    total = sum(price * qty for price, qty in lines)
    assert total == 7997
    _credit(conn, user, 10000)

    transfer_id = _hold(conn, a, user, seller, total)
    assert wallet_balance(conn, user) == 2003
    holds = conn.execute("SELECT amount FROM escrow_holds WHERE order_id = %s", [a]).fetchall()
    assert holds == [(7997,)]
    assert (
        _count(
            conn,
            "SELECT count(*) FROM ledger_transfers WHERE order_id = %s AND kind = 'hold'",
            [a],
        )
        == 1
    )

    with pytest.raises(PaymentRejected) as e:
        _hold(conn, a, user, seller, 1999)
    assert e.value.reason == Reason.ORDER_ALREADY_HELD
    assert wallet_balance(conn, user) == 2003

    params = list(inspect.signature(hold).parameters)
    assert params == ["conn", "order_id", "buyer_user_id", "seller_id", "amount"]

    with pytest.raises(UniqueViolation):
        conn.execute(
            "INSERT INTO escrow_holds (order_id, buyer_user_id, seller_id, amount, transfer_id)"
            " VALUES (%s, %s, %s, %s, %s)",
            [a, user, seller, 1999, transfer_id],
        )


def test_ledger_rows_cannot_be_updated_or_deleted(conn):
    user = _id("usr")
    assert wallet_balance(conn, user) == 0
    transfer_id = _credit(conn, user, 5000)

    def snapshot():
        transfer = conn.execute(
            "SELECT * FROM ledger_transfers WHERE transfer_id = %s", [transfer_id]
        ).fetchall()
        entries = conn.execute(
            "SELECT * FROM ledger_entries WHERE transfer_id = %s ORDER BY entry_id",
            [transfer_id],
        ).fetchall()
        return transfer, entries

    transfer, entries = snapshot()
    assert len(transfer) == 1
    assert len(entries) == 2

    statements = [
        "UPDATE ledger_entries SET amount = amount * 2 WHERE transfer_id = %s",
        "DELETE FROM ledger_entries WHERE transfer_id = %s",
        "UPDATE ledger_transfers SET order_id = 'ord_x' WHERE transfer_id = %s",
        "DELETE FROM ledger_transfers WHERE transfer_id = %s",
    ]
    for statement in statements:
        with pytest.raises(RaiseException) as e:
            with conn.transaction():
                conn.execute(statement, [transfer_id])
        assert "append-only" in str(e.value), statement

    assert snapshot() == (transfer, entries)
    assert wallet_balance(conn, user) == 5000


def test_writes_refuse_to_run_outside_a_transaction(conn):
    user, seller, a = _id("usr"), _id("sel"), _id("ord")
    k1, k2 = _id("key"), _id("key")
    assert _count(conn, "SELECT count(*) FROM wallets WHERE user_id = %s", [user]) == 0
    assert wallet_balance(conn, user) == 0

    with pytest.raises(NotInTransactionError):
        credit_wallet(conn, user, 5000, idempotency_key=k1)
    with pytest.raises(NotInTransactionError):
        seed_wallet(conn, user, 5000, idempotency_key=k2)
    assert _keyed(conn, k1) == 0
    assert _keyed(conn, k2) == 0

    _credit(conn, user, 5000)
    with pytest.raises(NotInTransactionError):
        hold(conn, order_id=a, buyer_user_id=user, seller_id=seller, amount=1000)
    assert escrow_status(conn, a) is None
    assert wallet_balance(conn, user) == 5000

    _hold(conn, a, user, seller, 1000)
    for fn in (release, refund):
        with pytest.raises(NotInTransactionError):
            fn(conn, a)
    assert escrow_status(conn, a) == "HELD"
    assert wallet_balance(conn, user) == 4000


def test_amounts_must_be_positive_integer_cents(conn):
    user, seller, a = _id("usr"), _id("sel"), _id("ord")
    rejected: list[str] = []
    assert wallet_balance(conn, user) == 0

    def refused(error, fn, amount):
        key = _id("key")
        assert _keyed(conn, key) == 0
        rejected.append(key)
        with pytest.raises(error):
            with conn.transaction():
                fn(conn, user, amount, idempotency_key=key)

    for amount in (True, 49.99, "100"):
        refused(TypeError, credit_wallet, amount)
    for amount in (0, -1):
        refused(ValueError, credit_wallet, amount)
    refused(TypeError, seed_wallet, True)
    refused(ValueError, seed_wallet, 0)

    _credit(conn, user, 5000)
    with pytest.raises(TypeError):
        _hold(conn, a, user, seller, True)
    with pytest.raises(ValueError):
        _hold(conn, a, user, seller, 0)

    for key in rejected:
        assert _keyed(conn, key) == 0
    assert wallet_balance(conn, user) == 5000
    assert escrow_status(conn, a) is None


def test_key_reused_for_another_wallet_is_refused(conn):
    a, b = _id("usr"), _id("usr")
    k = _id("key")
    assert wallet_balance(conn, a) == 0
    assert wallet_balance(conn, b) == 0
    assert _keyed(conn, k) == 0

    with conn.transaction():
        credit_wallet(conn, a, 5000, idempotency_key=k)

    # Same kind and amount: only the wallet differs.
    with pytest.raises(PaymentRejected) as e:
        with conn.transaction():
            credit_wallet(conn, b, 5000, idempotency_key=k)
    assert e.value.reason == Reason.IDEMPOTENCY_KEY_REUSED

    assert wallet_balance(conn, b) == 0
    assert wallet_balance(conn, a) == 5000
    assert _keyed(conn, k) == 1
