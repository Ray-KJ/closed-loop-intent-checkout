"""The checkout transaction (contracts §4, D4, D13, D14, D16), called as a function.

Each test builds its own mandate, catalog rows and funds with random ids and first asserts
the starting state (funds, no order, status), so it cannot pass on leftovers. A rule's failing
assert carries the rule's name.
"""

import threading

import psycopg
from checkout_helpers import (
    AFTER_EXPIRY,
    connect,
    count,
    raised,
    scenario,
    status_of,
)
from conftest import T0
from psycopg.types.json import Jsonb

from core import payment
from core.checkout import checkout
from core.checkout_gate import CheckoutRejected, Reason
from core.lifecycle import Reason as TransitionReason
from core.lifecycle import TransitionRejected


def _nothing_paid(conn, s, funds: int) -> None:
    assert payment.wallet_balance(conn, s.user_id) == funds, "money moved"
    assert count(conn, "orders", "intent_id", s.intent_id) == 0, "an order was stored"
    assert count(conn, "escrow_holds", "buyer_user_id", s.user_id) == 0, "a hold was stored"


def test_checkout_pays_an_autonomous_cart_into_escrow(test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, prices=(5000,), funds=20000)
    with connect(test_database_url) as conn:
        assert payment.wallet_balance(conn, s.user_id) == 20000
        assert count(conn, "orders", "intent_id", s.intent_id) == 0
        assert status_of(conn, s.intent_id) == "APPROVED"
        assert count(conn, "mandate_log", "intent_id", s.intent_id) == 0
        escrow_before = payment.balance(conn, payment.ESCROW)

        order_id = checkout(conn, s.intent_id, now=T0)

        assert order_id.startswith("ord_") and len(order_id) == len("ord_") + 16
        order = conn.execute(
            "SELECT intent_id, cart_hash, amount, seller_id, items FROM orders WHERE order_id = %s",
            [order_id],
        ).fetchone()
        variant = s.variants[0]
        assert order[:4] == (s.intent_id, s.cart_hash, 5000, s.seller_id)
        assert order[4] == [
            {
                "slot": "slot1",
                "product_id": variant["product_id"],
                "variant_id": variant["variant_id"],
                "prod_name": variant["prod_name"],
                "category": variant["category"],
                "color": variant["color"],
                "size": variant["size"],
                "qty": 1,
                "unit_price": 5000,
                "image_url": None,
            }
        ]
        assert payment.wallet_balance(conn, s.user_id) == 20000 - 5000
        assert payment.balance(conn, payment.ESCROW) - escrow_before == 5000
        assert payment.escrow_status(conn, order_id) == "HELD"
        assert status_of(conn, s.intent_id) == "FULFILLING"
        log = conn.execute(
            "SELECT from_status, to_status, actor, reason FROM mandate_log WHERE intent_id = %s",
            [s.intent_id],
        ).fetchall()
        reason = "autonomous checkout, verdict pass"
        assert log == [("APPROVED", "FULFILLING", "platform_ops", reason)]


def test_checkout_pays_a_two_slot_cart_as_one_order(test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, prices=(3000, 4500), funds=20000)
    with connect(test_database_url) as conn:
        _nothing_paid(conn, s, 20000)
        escrow_before = payment.balance(conn, payment.ESCROW)

        order_id = checkout(conn, s.intent_id, now=T0)

        assert count(conn, "orders", "intent_id", s.intent_id) == 1
        assert count(conn, "escrow_holds", "order_id", order_id) == 1
        assert payment.wallet_balance(conn, s.user_id) == 20000 - 7500
        assert payment.balance(conn, payment.ESCROW) - escrow_before == 7500
        items = conn.execute("SELECT items FROM orders WHERE order_id = %s", [order_id]).fetchone()
        assert [item["slot"] for item in items[0]] == ["slot1", "slot2"]


def test_checkout_without_a_cart_is_refused(test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, recorded=False, funds=20000)
    with connect(test_database_url) as conn:
        _nothing_paid(conn, s, 20000)
        assert status_of(conn, s.intent_id) == "APPROVED"

        error = raised(lambda: checkout(conn, s.intent_id, now=T0), CheckoutRejected)

        assert error is not None and error.reason == Reason.NO_CART
        _nothing_paid(conn, s, 20000)
        assert status_of(conn, s.intent_id) == "APPROVED"


def test_checkout_refuses_a_failed_verdict_and_moves_no_money(test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, overall="fail", funds=20000)
    with connect(test_database_url) as conn:
        # The hash is set by hand so that no_checkout_hash cannot fire before the verdict.
        conn.execute(
            "UPDATE mandates SET checkout_hash = %s WHERE intent_id = %s",
            [s.cart_hash, s.intent_id],
        )
        _nothing_paid(conn, s, 20000)

        error = raised(lambda: checkout(conn, s.intent_id, now=T0), CheckoutRejected)

        assert error is not None and error.reason == Reason.VERDICT_NOT_PASS, (
            "gate_runs: checkout paid a cart whose verdict failed"
        )
        _nothing_paid(conn, s, 20000)
        assert status_of(conn, s.intent_id) == "APPROVED"


def test_checkout_refuses_a_confirm_cart_that_has_a_hash_but_no_approval(
    test_database_url, fresh_user
):
    s = scenario(test_database_url, fresh_user, mode="confirm", funds=20000)
    with connect(test_database_url) as conn:
        conn.execute(
            "UPDATE mandates SET checkout_hash = %s WHERE intent_id = %s",
            [s.cart_hash, s.intent_id],
        )
        _nothing_paid(conn, s, 20000)
        assert count(conn, "approvals", "intent_id", s.intent_id) == 0

        error = raised(lambda: checkout(conn, s.intent_id, now=T0), CheckoutRejected)

        assert error is not None and error.reason == Reason.NO_CART_APPROVAL
        _nothing_paid(conn, s, 20000)

        conn.execute(
            "INSERT INTO approvals (intent_id, cart_hash, credential_id, assertion, approved_at)"
            " VALUES (%s, %s, 'cred', %s, %s)",
            [s.intent_id, s.cart_hash, Jsonb({}), T0],
        )
        order_id = checkout(conn, s.intent_id, now=T0)
        assert order_id.startswith("ord_")
        assert status_of(conn, s.intent_id) == "FULFILLING"


def test_checkout_catches_a_price_rise_since_the_check(test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, prices=(5000,), funds=20000)
    with connect(test_database_url) as conn:
        _nothing_paid(conn, s, 20000)
        conn.execute(
            "UPDATE variants SET price = 5500 WHERE variant_id = %s", [s.variants[0]["variant_id"]]
        )
        assert conn.execute(
            "SELECT price FROM variants WHERE variant_id = %s", [s.variants[0]["variant_id"]]
        ).fetchone() == (5500,)

        error = raised(lambda: checkout(conn, s.intent_id, now=T0), CheckoutRejected)

        assert error is not None and error.reason == Reason.CART_HASH_MISMATCH, (
            "reprice_in_transaction: a price rise was paid at the old price"
        )
        _nothing_paid(conn, s, 20000)
        assert status_of(conn, s.intent_id) == "APPROVED"


def test_checkout_catches_a_price_drop_since_the_check(test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, prices=(5000,), funds=20000)
    with connect(test_database_url) as conn:
        _nothing_paid(conn, s, 20000)
        conn.execute(
            "UPDATE variants SET price = 4500 WHERE variant_id = %s", [s.variants[0]["variant_id"]]
        )
        assert conn.execute(
            "SELECT price FROM variants WHERE variant_id = %s", [s.variants[0]["variant_id"]]
        ).fetchone() == (4500,)

        error = raised(lambda: checkout(conn, s.intent_id, now=T0), CheckoutRejected)

        assert error is not None and error.reason == Reason.CART_HASH_MISMATCH, (
            "a price drop since the check was not refused as cart_hash_mismatch"
        )
        _nothing_paid(conn, s, 20000)
        assert status_of(conn, s.intent_id) == "APPROVED"


def test_checkout_refuses_a_cart_with_too_little_stock(test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, prices=(5000,), qtys=(2,), stock=5, funds=20000)
    with connect(test_database_url) as conn:
        _nothing_paid(conn, s, 20000)
        conn.execute(
            "UPDATE variants SET stock = 1 WHERE variant_id = %s", [s.variants[0]["variant_id"]]
        )

        error = raised(lambda: checkout(conn, s.intent_id, now=T0), CheckoutRejected)

        assert error is not None and error.reason == Reason.OUT_OF_STOCK, (
            "stock_check: checkout paid for stock that is not there"
        )
        _nothing_paid(conn, s, 20000)
        assert status_of(conn, s.intent_id) == "APPROVED"


def test_checkout_holds_variant_prices_until_it_commits(test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, prices=(5000,), funds=20000)
    variant_id = s.variants[0]["variant_id"]
    done = threading.Event()
    with connect(test_database_url) as conn, connect(test_database_url) as other:
        _nothing_paid(conn, s, 20000)

        def bump() -> None:
            other.execute("UPDATE variants SET price = 5001 WHERE variant_id = %s", [variant_id])
            done.set()

        thread = threading.Thread(target=bump)
        with conn.transaction():
            checkout(conn, s.intent_id, now=T0)
            thread.start()
            thread.join(0.5)
            blocked = not done.is_set()
            assert blocked, "variant_lock: a price changed while checkout held it"
        thread.join(5)

        assert done.is_set(), "the price update never finished after the commit"
        price = conn.execute(
            "SELECT price FROM variants WHERE variant_id = %s", [variant_id]
        ).fetchone()[0]
        assert price == 5001


def test_concurrent_checkouts_of_one_mandate_pay_once(test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, prices=(5000,), funds=20000)
    result: dict = {}
    with connect(test_database_url) as conn, connect(test_database_url) as other:
        _nothing_paid(conn, s, 20000)
        escrow_before = payment.balance(conn, payment.ESCROW)

        def second() -> None:
            try:
                result["order_id"] = checkout(other, s.intent_id, now=T0)
            except Exception as e:  # noqa: BLE001
                result["error"] = e

        thread = threading.Thread(target=second)
        with conn.transaction():
            order_id = checkout(conn, s.intent_id, now=T0)
            thread.start()
            thread.join(0.5)
            assert thread.is_alive(), "the second checkout did not wait for the first"
        thread.join(5)

        assert not thread.is_alive(), "the second checkout never finished"
        error = result.get("error")
        refused = isinstance(error, TransitionRejected)
        assert refused and error.reason == TransitionReason.NOT_ALLOWED, (
            f"mandate_lock: second concurrent checkout was not refused (got {result!r})"
        )
        assert count(conn, "orders", "intent_id", s.intent_id) == 1
        assert count(conn, "escrow_holds", "order_id", order_id) == 1
        assert payment.balance(conn, payment.ESCROW) - escrow_before == 5000


def test_checkout_with_insufficient_funds_changes_nothing(test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, prices=(5000,), funds=1000)
    with connect(test_database_url) as conn:
        _nothing_paid(conn, s, 1000)
        assert status_of(conn, s.intent_id) == "APPROVED"

        error = raised(lambda: checkout(conn, s.intent_id, now=T0), payment.PaymentRejected)

        assert error is not None and error.reason == payment.Reason.INSUFFICIENT_FUNDS
        _nothing_paid(conn, s, 1000)
        assert status_of(conn, s.intent_id) == "APPROVED"
        assert count(conn, "mandate_log", "intent_id", s.intent_id) == 0


def test_checkout_on_an_expired_mandate_moves_it_to_expired(test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, prices=(5000,), funds=20000)
    with connect(test_database_url) as conn:
        _nothing_paid(conn, s, 20000)
        assert status_of(conn, s.intent_id) == "APPROVED"

        error = raised(lambda: checkout(conn, s.intent_id, now=AFTER_EXPIRY), TransitionRejected)

        assert error is not None and error.reason == TransitionReason.EXPIRED
        assert status_of(conn, s.intent_id) == "EXPIRED", (
            "persist_expiry_on_checkout: expired mandate was not moved to EXPIRED"
        )
        log = conn.execute(
            "SELECT from_status, to_status, actor, reason FROM mandate_log WHERE intent_id = %s",
            [s.intent_id],
        ).fetchall()
        assert log == [("APPROVED", "EXPIRED", "platform_ops", "expired")]
        _nothing_paid(conn, s, 20000)


def test_a_mandate_can_have_only_one_order(test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, prices=(5000,), funds=0)
    insert = (
        "INSERT INTO orders (order_id, intent_id, cart_hash, amount, seller_id, items, created_at)"
        " VALUES (%s, %s, %s, 5000, %s, %s, %s)"
    )
    with connect(test_database_url) as conn:
        assert count(conn, "orders", "intent_id", s.intent_id) == 0

        def add(order_id: str) -> None:
            conn.execute(
                insert, [order_id, s.intent_id, s.cart_hash, s.seller_id, Jsonb([]), T0]
            )

        add("ord_first_" + s.intent_id)

        error = raised(lambda: add("ord_second_" + s.intent_id), psycopg.errors.UniqueViolation)

        assert error is not None, (
            "one_order_per_mandate: a second order was stored for one mandate"
        )
