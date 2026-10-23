"""Ship, deliver and revoke: the moves after payment (contracts §4, §5, D13, D16, D22, D33,
D37).

Each opens one transaction and takes its locks in one order: mandate, then order, then the
escrow hold (inside payment's settlement), then the wallet. Ship takes the order lock only,
so it never waits for a mandate while holding an order. Every path that changes an order's
`shipped_at`, `delivered_at` or escrow locks the order first, with the one query
_LOCK_ORDER, and reads its state after the lock (Core's transactions are READ COMMITTED, so
each statement sees what the lock holder committed).

ship and deliver are demo simulators open to any user; revoke answers only for the caller's
mandate (D37). When two refusals apply, `not_held` comes first: once the money has moved,
nothing else about the order matters (Q4 c). Deliver moves the escrow and the mandate in
the same transaction and sets `delivered_at` on a match and a mismatch alike (Q4 b). Revoke
refunds a paid, unshipped order in the same transaction as the move; a revoke that finds
the mandate expired records EXPIRED by `platform_ops` and commits it (D16). A running run
of the mandate is left alone (Q1).

Lines marked `# rule:` are each guarded by a deletion test.
"""

from datetime import datetime

from psycopg import Connection, sql
from psycopg.rows import dict_row

from core import intents, lifecycle, mandates, orders, payment
from core.lifecycle import Move, TransitionRejected
from core.mandates import _lock_own
from core.orders import OrderNotFound

_LOCK_ORDER = sql.SQL(
    "SELECT order_id, intent_id, cart_hash, shipped_at FROM orders WHERE order_id = %(order_id)s"
)
_LOCK_ORDER += sql.SQL(" FOR UPDATE")  # rule: order_lock
_READ_ORDER = "SELECT intent_id FROM orders WHERE order_id = %s"
_ORDER_OF = "SELECT order_id FROM orders WHERE intent_id = %s"
_READ_MANDATE = f"SELECT {intents._COLUMNS} FROM mandates WHERE intent_id = %s"
_LOCK_MANDATE = _READ_MANDATE + " FOR UPDATE"


class OrderRefused(Exception):
    """Ship or deliver refused the order; `reason` is the 409's."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def ship(conn: Connection, order_id: str, *, now: datetime) -> str:
    """Set the order's `shipped_at`; return its id. Raises OrderNotFound, and OrderRefused
    (`not_held`, then `already_shipped`)."""
    with conn.transaction():
        order = _lock_order(conn, order_id)
        if payment.escrow_status(conn, order_id) != "HELD":  # rule: ship_needs_held
            raise OrderRefused("not_held")
        if order["shipped_at"] is not None:  # rule: ship_once
            raise OrderRefused("already_shipped")
        conn.execute("UPDATE orders SET shipped_at = %s WHERE order_id = %s", [now, order_id])
    return order_id


def deliver(conn: Connection, order_id: str, *, matches: bool, now: datetime) -> str:
    """Settle a shipped order and end its mandate; return its id.

    `matches` releases escrow to the seller and ends the mandate COMPLETED, or
    COMPLETED_WITH_EXCEPTIONS if the paid cart had exception rows; a mismatch refunds the
    buyer and ends it FAILED. Raises OrderNotFound, and OrderRefused (`not_held`, then
    `not_shipped`); nothing is written then.
    """
    with conn.transaction():
        _deliver(conn, order_id, matches=matches, now=now)
    return order_id


def _deliver(conn: Connection, order_id: str, *, matches: bool, now: datetime) -> None:
    """The body of deliver, inside its transaction."""
    found = conn.execute(_READ_ORDER, [order_id]).fetchone()
    if found is None:
        raise OrderNotFound(order_id)
    intent_id = found[0]
    lock_mandate = _read_mandate
    lock_mandate = _lock_mandate  # rule: deliver_locks_mandate
    mandate = lock_mandate(conn, intent_id)
    order = _lock_order(conn, order_id)
    if payment.escrow_status(conn, order_id) != "HELD":  # rule: deliver_needs_held
        raise OrderRefused("not_held")
    if order["shipped_at"] is None:  # rule: deliver_needs_shipped
        raise OrderRefused("not_shipped")

    verdict = orders.paid_verdict(conn, intent_id, order["cart_hash"])
    done = "COMPLETED"
    done = "COMPLETED_WITH_EXCEPTIONS" if _has_exception_row(verdict) else done  # noqa: E501  # rule: deliver_exceptions
    settle, to = payment.refund, "FAILED"
    settle, to = (payment.release, done) if matches else (settle, to)  # noqa: E501  # rule: deliver_match_releases
    move = lifecycle.check_transition(
        mandate["status"], to, actor="platform_ops", expires_at=mandate["expires_at"], now=now
    )
    settle(conn, order_id)
    reason = "delivered, matches the order" if matches else "delivered, does not match the order"
    mandates._record_move(conn, intent_id, move, reason, now)
    conn.execute("UPDATE orders SET delivered_at = %s WHERE order_id = %s", [now, order_id])


def revoke(conn: Connection, intent_id: str, *, user_id: str, now: datetime) -> None:
    """The user's cancel: move the caller's mandate to REVOKED, refunding a paid, unshipped
    order in the same transaction.

    An expired mandate (an unreadable `expires_at` included) is moved to EXPIRED by
    `platform_ops` instead, and that move is committed; the call then returns normally.
    Raises MandateNotFound for a missing mandate or another user's (D37), and
    TransitionRejected (`terminal_state`, `already_shipped`); nothing is written then.
    """
    with conn.transaction():
        _revoke(conn, intent_id, user_id=user_id, now=now)


def _revoke(conn: Connection, intent_id: str, *, user_id: str, now: datetime) -> None:
    """The body of revoke, inside its transaction."""
    lock = intents.own_row
    lock = _lock_own  # rule: revoke_locks_mandate
    row = lock(conn, intent_id, user_id)
    status = row["status"]
    order = None
    shipped = None
    if status == "FULFILLING":
        found = conn.execute(_ORDER_OF, [intent_id]).fetchone()
        if found is None:
            raise RuntimeError(f"FULFILLING mandate {intent_id} has no order")
        order = _lock_order(conn, found[0])
        shipped = False
        shipped = order["shipped_at"] is not None  # rule: revoke_checks_shipped
    try:
        move = lifecycle.check_transition(
            status, "REVOKED", actor="user", expires_at=row["expires_at"], now=now, shipped=shipped
        )
    except TransitionRejected as e:
        # An unreadable expires_at counts as expired, as the read side decides it (P4).
        unreadable = e.reason == lifecycle.Reason.INVALID_EXPIRES_AT
        expiry = e.move
        expiry = Move(status, "EXPIRED", "platform_ops") if unreadable else expiry
        if expiry is None:  # rule: revoke_reraises_other_rejection
            raise
        mandates._record_move(conn, intent_id, expiry, "expired", now)  # noqa: E501  # rule: revoke_expiry_persisted
        return
    reason = "revoked by the user"
    if order is not None:
        payment.refund(conn, order["order_id"])  # rule: revoke_refunds
        reason = "revoked by the user, escrow refunded"
    mandates._record_move(conn, intent_id, move, reason, now)


def _lock_order(conn: Connection, order_id: str) -> dict:
    """Lock the order row and read it after the lock. Raises OrderNotFound."""
    cur = conn.cursor(row_factory=dict_row)
    row = cur.execute(_LOCK_ORDER, {"order_id": order_id}).fetchone()
    if row is None:
        raise OrderNotFound(order_id)
    return row


def _read_mandate(conn: Connection, intent_id: str) -> dict:
    """The mandate row, unlocked, with no owner check."""
    return conn.cursor(row_factory=dict_row).execute(_READ_MANDATE, [intent_id]).fetchone()


def _lock_mandate(conn: Connection, intent_id: str) -> dict:
    """The mandate row, locked, with no owner check (deliver is open to any user)."""
    return conn.cursor(row_factory=dict_row).execute(_LOCK_MANDATE, [intent_id]).fetchone()


def _has_exception_row(verdict: dict) -> bool:
    """Whether the paid cart's verdict had any `exception` row (D33)."""
    return any(row["result"] == "exception" for row in verdict["constraints"])
