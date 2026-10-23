"""The read side of orders: the order view, the caller's list and the order detail
(contracts §5 "Order view", §6, D37, D38).

Reads only; nothing here writes. The view shows the items exactly as checkout stored them,
never re-read from the catalog, so it never changes when the catalog does (D38). `escrow` is
derived from the ledger on read (payment.escrow_status); `status` and `mode` are the
mandate's, `status` as stored; `seller_name` is read from `sellers` at view time (Q4 a), and
is the order's `seller_id` when that seller row no longer exists (Q5).
list_orders and order_detail answer only for the caller's orders; another user's order is
not found, like a missing one (D37). order_view has no owner check: the ship and deliver
simulators are open to any user.

Lines marked `# rule:` are each guarded by a deletion test.
"""

from collections.abc import Mapping
from datetime import UTC, datetime

from psycopg import Connection, sql
from psycopg.rows import dict_row

from core import intents, payment
from core.mandates import _format_time

# A seller row that no longer exists gives a null `seller_name` (a LEFT JOIN, so the order
# still lists); _view then shows the order's `seller_id` as the name (Q5).
_VIEW = sql.SQL(
    "SELECT o.order_id, o.intent_id, o.cart_hash, o.amount, o.seller_id, o.items, o.shipped_at,"
    " o.delivered_at, o.created_at, m.status, m.mode, m.user_id, s.name AS seller_name"
    " FROM orders o JOIN mandates m ON m.intent_id = o.intent_id"
    " LEFT JOIN sellers s ON s.seller_id = o.seller_id WHERE true"
)
_LIST = sql.Composed([_VIEW])
_LIST += sql.SQL(" AND m.user_id = %(user_id)s")  # rule: orders_own_only
_LIST += sql.SQL(" ORDER BY o.created_at DESC, o.order_id DESC")  # rule: orders_newest_first
_ONE = _VIEW + sql.SQL(" AND o.order_id = %(order_id)s")
_PAID_CART = sql.SQL("SELECT verdict FROM carts WHERE intent_id = %(intent_id)s")
_PAID_CART += sql.SQL(" AND cart_hash = %(cart_hash)s")  # rule: paid_cart_by_hash
_PAID_CART += sql.SQL(" ORDER BY cart_seq DESC LIMIT 1")


class OrderNotFound(LookupError):
    """No order has this order_id, or its mandate belongs to another user (D37)."""


def list_orders(conn: Connection, user_id: str) -> list[dict]:
    """The caller's order views, newest `created_at` first."""
    rows = conn.cursor(row_factory=dict_row).execute(_LIST, {"user_id": user_id}).fetchall()
    return [_view(conn, row) for row in rows]


def order_view(conn: Connection, order_id: str) -> dict:
    """The order view, for any caller. Raises OrderNotFound."""
    return _view(conn, _read(conn, order_id))


def order_detail(conn: Connection, order_id: str, user_id: str) -> dict:
    """The view plus the paid cart's `verdict` and the mandate's `log`. Raises OrderNotFound
    for a missing order or another user's."""
    row = _read(conn, order_id)
    if row["user_id"] != user_id:  # rule: order_owner_only
        raise OrderNotFound(order_id)
    return {
        **_view(conn, row),
        "verdict": paid_verdict(conn, row["intent_id"], row["cart_hash"]),
        "log": _log(conn, row["intent_id"]),
    }


def paid_verdict(conn: Connection, intent_id: str, cart_hash: str) -> dict | None:
    """The verdict of the mandate's newest stored cart with this hash, or None."""
    params = {"intent_id": intent_id, "cart_hash": cart_hash}
    row = conn.execute(_PAID_CART, params).fetchone()
    return row[0] if row is not None else None


def _read(conn: Connection, order_id: str) -> dict:
    row = conn.cursor(row_factory=dict_row).execute(_ONE, {"order_id": order_id}).fetchone()
    if row is None:
        raise OrderNotFound(order_id)
    return row


def _time(moment: datetime | None) -> str | None:
    return _format_time(moment.astimezone(UTC)) if moment is not None else None


def _view(conn: Connection, row: Mapping) -> dict:
    seller_name = row["seller_name"]
    seller_name = row["seller_id"] if seller_name is None else seller_name  # noqa: E501  # rule: seller_name_fallback
    return {
        "order_id": row["order_id"],
        "intent_id": row["intent_id"],
        "cart_hash": row["cart_hash"],
        "amount": row["amount"],
        "escrow": payment.escrow_status(conn, row["order_id"]),
        "shipped_at": _time(row["shipped_at"]),
        "delivered_at": _time(row["delivered_at"]),
        "created_at": _time(row["created_at"]),
        "status": row["status"],
        "mode": row["mode"],
        "seller_id": row["seller_id"],
        "seller_name": seller_name,
        "items": row["items"],
    }


def _log(conn: Connection, intent_id: str) -> list[dict]:
    """The mandate's §4 log, oldest first, in the shape intents.intent_detail writes."""
    entries = conn.cursor(row_factory=dict_row).execute(intents._READ_LOG, [intent_id])
    return [
        {
            "intent_id": entry["intent_id"],
            "from": entry["from_status"],
            "to": entry["to_status"],
            "actor": entry["actor"],
            "reason": entry["reason"],
            "at": _format_time(entry["at"].astimezone(UTC)),
        }
        for entry in entries.fetchall()
    ]
