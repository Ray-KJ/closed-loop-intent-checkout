"""The checkout transaction and `/approve-cart` (contracts §4 "Checkout is one database
transaction", §5 "Idempotency", D4, D13, D14, D23, D39).

checkout pays a stored cart in one transaction: lock the mandate row and read it, check the
transition, price the cart again from the catalog under a share lock, run the gate, check
stock, move the mandate APPROVED -> FULFILLING, store the order and debit the wallet into
escrow. All of it commits or none of it does, except that an expired mandate's move to
EXPIRED is committed before the refusal is raised (D16). Stock is checked, never reduced.

approve_cart is the confirm-mode entry: under the mandate lock it replays or refuses an
idempotency key, checks state and mode, refuses while the mandate has a run in progress
(read under the same lock, C39), checks cart and verdict, verifies the passkey assertion
over the cart hash, stores the approval record and `checkout_hash`, then pays through the
same code. A failed call leaves no approval record. Only a success is stored under a key.

Lines marked `# rule:` are each guarded by a deletion test.
"""

import secrets
from datetime import datetime

from psycopg import Connection, sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url

from core import carts, images, passkeys, payment
from core.canonical import canonical_hash
from core.checkout_gate import CheckoutRejected, Reason, check_checkout
from core.db import require_transaction
from core.intents import _COLUMNS
from core.lifecycle import Move, TransitionRejected, check_transition
from core.mandates import MandateNotFound, _lock_own, _record_move

_LOCK_MANDATE = sql.SQL(f"SELECT {_COLUMNS} FROM mandates WHERE intent_id = %s")
_LOCK_MANDATE += sql.SQL(" FOR UPDATE")  # rule: mandate_lock
_READ_APPROVAL = (
    "SELECT intent_id, cart_hash, credential_id, approved_at FROM approvals"
    " WHERE intent_id = %s AND cart_hash = %s"
)
_READ_RUNNING = "SELECT 1 FROM runs WHERE intent_id = %s AND state = 'running'"
_READ_VARIANT_VIEW = (
    "SELECT v.variant_id, v.stock, v.color, v.size, p.prod_name, p.category FROM variants v"
    " JOIN products p ON p.product_id = v.product_id WHERE v.variant_id = ANY(%s)"
)
_INSERT_ORDER = (
    "INSERT INTO orders (order_id, intent_id, cart_hash, amount, seller_id, items, created_at)"
    " VALUES (%s, %s, %s, %s, %s, %s, %s)"
)
_INSERT_APPROVAL = (
    "INSERT INTO approvals (intent_id, cart_hash, credential_id, assertion, approved_at)"
    " VALUES (%s, %s, %s, %s, %s)"
)
_STORE_HASH = "UPDATE mandates SET checkout_hash = %s WHERE intent_id = %s"
_FIND_KEY = sql.SQL(
    "SELECT request_hash, response FROM idempotency_keys WHERE idempotency_key = %(key)s"
)
_FIND_KEY += sql.SQL(" AND user_id = %(user_id)s")  # rule: key_scoped_to_caller
_INSERT_KEY = (
    "INSERT INTO idempotency_keys (user_id, idempotency_key, request_hash, response, created_at)"
    " VALUES (%s, %s, %s, %s, %s)"
)
_ASSERTION_FIELDS = ("credential_id", "authenticator_data", "client_data_json", "signature")


class ApproveRefused(Exception):
    """`/approve-cart` refuses before or instead of paying; `reason` is the contract's."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def checkout(conn: Connection, intent_id: str, *, now: datetime) -> str:
    """Pay the mandate's stored cart into escrow in one transaction; return the order id.

    Works for both modes; in confirm mode the stored approval record must exist. Inside a
    caller's transaction the block is a savepoint. Raises MandateNotFound, TransitionRejected
    (`terminal_state`, `not_allowed`, `expired`, `invalid_expires_at`), CheckoutRejected (any
    gate reason, `no_cart`, `out_of_stock`) and payment.PaymentRejected (`insufficient_funds`).
    Everything raised rolls back the whole block, except the EXPIRED move of an expired
    mandate, which is committed before the TransitionRejected is raised.
    """
    with conn.transaction():
        row = _lock(conn, intent_id)
        expired = _begin(conn, row, now=now)
        if expired is None:
            return _pay(conn, row, now=now)
    # Raised outside the block, so the EXPIRED move above is committed, not rolled back.
    raise expired


def approve_cart(
    conn: Connection,
    intent_id: str,
    *,
    user_id: str,
    assertion: dict,
    idempotency_key: str,
    now: datetime,
) -> dict:
    """Verify the passkey over the stored cart, approve it and pay; return the 200 body.

    `assertion` is the /sign body shape. The idempotency lookup runs after the mandate lock,
    so a second request that waited on the lock sees the first one's committed row. Raises
    MandateNotFound, ApproveRefused (`idempotency_key_reused`, `not_allowed`,
    `run_in_progress`, `no_cart`, `verdict_fail`), TransitionRejected,
    passkeys.PasskeyRejected, CheckoutRejected and payment.PaymentRejected. Any raise rolls
    back the approval record, the sign count and the payment, except the committed EXPIRED
    move of an expired mandate.
    """
    with conn.transaction():
        outcome = _approve(
            conn, intent_id, user_id=user_id, assertion=assertion, key=idempotency_key, now=now
        )
    if isinstance(outcome, TransitionRejected):
        # Raised outside the block, so the EXPIRED move is committed, not rolled back.
        raise outcome
    return outcome


def _approve(
    conn: Connection, intent_id: str, *, user_id: str, assertion: dict, key: str, now: datetime
) -> dict | TransitionRejected:
    """The body of approve_cart, inside its transaction: the 200 body, or the expiry
    rejection for the caller to raise after the commit."""
    row = _lock_own(conn, intent_id, user_id)
    request_hash = canonical_hash(
        {"intent_id": intent_id, "assertion": {k: assertion[k] for k in _ASSERTION_FIELDS}}
    )
    cur = conn.cursor(row_factory=dict_row)
    stored = cur.execute(_FIND_KEY, {"key": key, "user_id": user_id}).fetchone()
    if stored is not None and stored["request_hash"] != request_hash:  # rule: replay_same_request
        raise ApproveRefused("idempotency_key_reused")
    if stored is not None:  # rule: replay_returns_first
        return stored["response"]

    expired = _begin(conn, row, now=now)
    if expired is not None:
        return expired
    if row["mode"] != "confirm":  # rule: approve_confirm_only
        raise ApproveRefused("not_allowed")
    if conn.execute(_READ_RUNNING, [intent_id]).fetchone() is not None:  # noqa: E501  # rule: approve_refuses_while_running
        raise ApproveRefused("run_in_progress")
    latest = carts.latest_cart(conn, intent_id)
    if latest is None:  # rule: approve_needs_cart
        raise ApproveRefused("no_cart")
    if latest["verdict"] is None:  # rule: approve_needs_verdict
        raise ApproveRefused("no_cart")
    if latest["verdict"]["overall"] == "fail":  # rule: approve_refuses_fail
        raise ApproveRefused("verdict_fail")

    # The challenge is the cart hash as 32 raw bytes, not its "sha256:<hex>" text.
    challenge = bytes.fromhex(latest["cart_hash"].removeprefix("sha256:"))
    passkeys.verify_assertion(conn, user_id=user_id, assertion=assertion, challenge=challenge)  # noqa: E501  # rule: approve_verifies_passkey

    # The same normalisation verify_assertion applies before it checks the credential.
    credential_id = assertion["credential_id"]
    credential_id = bytes_to_base64url(base64url_to_bytes(credential_id))  # noqa: E501  # rule: credential_id_normalised
    raw = {k: assertion[k] for k in _ASSERTION_FIELDS[1:]}
    conn.execute(_INSERT_APPROVAL, [intent_id, latest["cart_hash"], credential_id, Jsonb(raw), now])
    conn.execute(_STORE_HASH, [latest["cart_hash"], intent_id])  # noqa: E501  # rule: approve_stores_checkout_hash
    row = {**row, "checkout_hash": latest["cart_hash"]}

    order_id = _pay(conn, row, now=now)
    body = {"intent_id": intent_id, "status": "FULFILLING", "order_id": order_id}
    conn.execute(_INSERT_KEY, [user_id, key, request_hash, Jsonb(body), now])
    return body


def _lock(conn: Connection, intent_id: str) -> dict:
    """Lock the mandate row and read it after the lock. Raises MandateNotFound."""
    row = conn.cursor(row_factory=dict_row).execute(_LOCK_MANDATE, [intent_id]).fetchone()
    if row is None:
        raise MandateNotFound(intent_id)
    return row


def _begin(conn: Connection, row: dict, *, now: datetime) -> TransitionRejected | None:
    """Ask the lifecycle whether the mandate may move to FULFILLING.

    Raises the rejection when nothing is to be saved (terminal, not allowed, unreadable
    expiry). For an expired mandate, records the move to EXPIRED and returns the rejection
    instead, so the caller raises it once its block has committed (D16). None means go on.
    """
    try:
        check_transition(
            row["status"],
            "FULFILLING",
            actor="platform_ops",
            expires_at=row["expires_at"],
            now=now,
        )
    except TransitionRejected as e:
        if e.move is None:
            raise
        _record_move(conn, row["intent_id"], e.move, "expired", now)  # noqa: E501  # rule: persist_expiry_on_checkout
        return e
    return None


def _pay(conn: Connection, row: dict, *, now: datetime) -> str:
    """Re-price the stored cart, run the gate, check stock, then move, order and debit.

    Inside the caller's transaction. The debit is the re-priced total, never the stored one.
    The mandate lock is already held; the variant rows are locked by the pricing and the
    wallet row here, all before the first write.
    """
    require_transaction(conn)
    intent_id = row["intent_id"]
    stored = carts.latest_cart(conn, intent_id)
    if stored is None:
        raise CheckoutRejected(Reason.NO_CART)
    cart = stored["cart"]
    cart = carts.price_cart(
        conn, intent_id, stored["cart"]["items"], lock=True
    )  # rule: reprice_in_transaction  # noqa: E501
    cart_hash = canonical_hash(cart)
    cur = conn.cursor(row_factory=dict_row)
    approval = cur.execute(_READ_APPROVAL, [intent_id, cart_hash]).fetchone()
    check_checkout(row, cart, stored["verdict"], approval=approval, now=now)  # rule: gate_runs

    variant_ids = [item["variant_id"] for item in cart["items"]]
    views = {v["variant_id"]: v for v in cur.execute(_READ_VARIANT_VIEW, [variant_ids]).fetchall()}
    for item in cart["items"]:
        have = views[item["variant_id"]]["stock"]
        if have < item["qty"]:  # rule: stock_check
            raise CheckoutRejected(Reason.OUT_OF_STOCK)
    payment._lock_wallet(conn, row["user_id"])

    if row["mode"] == "autonomous":
        reason = "autonomous checkout, verdict pass"
    else:
        reason = "confirm checkout, cart approved with passkey"
    _record_move(conn, intent_id, Move(row["status"], "FULFILLING", "platform_ops"), reason, now)
    order_id = "ord_" + secrets.token_hex(8)
    items = [_order_item(item, views[item["variant_id"]]) for item in cart["items"]]
    conn.execute(
        _INSERT_ORDER,
        [order_id, intent_id, cart_hash, cart["total"], cart["seller_id"], Jsonb(items), now],
    )
    payment.hold(
        conn,
        order_id=order_id,
        buyer_user_id=row["user_id"],
        seller_id=cart["seller_id"],
        amount=cart["total"],
    )
    return order_id


def _order_item(item: dict, view: dict) -> dict:
    """An item of the order view as at checkout (contracts §6); `image_url` is the variant's
    photo URL at checkout, or null when Core has none."""
    order_item = {
        "slot": item["slot"],
        "product_id": item["product_id"],
        "variant_id": item["variant_id"],
        "prod_name": view["prod_name"],
        "category": view["category"],
        "color": view["color"],
        "size": view["size"],
        "qty": item["qty"],
        "unit_price": item["unit_price"],
        "image_url": None,
    }
    order_item["image_url"] = images.image_url(item["variant_id"])  # rule: order_image
    return order_item
