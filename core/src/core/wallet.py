"""The caller's wallet: its balance, its held escrow and its entries, and the demo-funds
credit (contracts §5 "Wallet", §6, D12, D38, proposal C16).

wallet_view is read-only. `balance` is the sum of the caller's wallet entries and
`escrow_held` the sum of the caller's holds that no release or refund has settled; both are
computed on read, never stored (D12). Entries come newest first, by `entry_id`.

demo_funds credits the caller's wallet from the `seed` account under an `Idempotency-Key`
scoped to the caller (§5 "Idempotency"). The key lookup runs after the wallet lock, so a
second request with the same key waits for the first and then sees its committed row. Only
a success is stored and replayed (C26). The key shares approve-cart's rows, one key space per
caller (Q3). The ledger gets a key made from (user_id, key), so two users' keys never meet
in the ledger's unique key column (C30).

Lines marked `# rule:` are each guarded by a deletion test.
"""

from datetime import UTC, datetime

from psycopg import Connection, sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from core import payment
from core.canonical import canonical_hash
from core.mandates import _format_time

_ESCROW_HELD = sql.SQL("SELECT coalesce(sum(h.amount), 0) FROM escrow_holds h WHERE true")
_ESCROW_HELD += sql.SQL(" AND h.buyer_user_id = %(user_id)s")  # rule: escrow_held_own
_UNSETTLED = (
    " AND NOT EXISTS (SELECT 1 FROM ledger_transfers t WHERE t.order_id = h.order_id"
    " AND t.kind IN ('release', 'refund'))"
)
_ESCROW_HELD += sql.SQL(_UNSETTLED)  # rule: escrow_held_only_held
_ENTRIES = sql.SQL(
    "SELECT e.entry_id, e.account, e.amount, e.transfer_id, t.kind, t.order_id, e.created_at"
    " FROM ledger_entries e JOIN ledger_transfers t ON t.transfer_id = e.transfer_id WHERE true"
)
_ENTRIES += sql.SQL(" AND e.account = %(account)s")  # rule: entries_own_wallet
_ENTRIES += sql.SQL(" ORDER BY e.entry_id DESC")  # rule: entries_newest_first
_FIND_KEY = sql.SQL(
    "SELECT request_hash, response FROM idempotency_keys WHERE idempotency_key = %(key)s"
)
_FIND_KEY += sql.SQL(" AND user_id = %(user_id)s")  # rule: demo_key_scoped
_INSERT_KEY = (
    "INSERT INTO idempotency_keys (user_id, idempotency_key, request_hash, response, created_at)"
    " VALUES (%s, %s, %s, %s, %s)"
)


class DemoFundsRefused(Exception):
    """Demo funds refused the request; `reason` is the 409's. Deliberately not a ValueError,
    so a programming error is never caught as a refusal."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def wallet_view(conn: Connection, user_id: str) -> dict:
    """`{balance, escrow_held, entries}` for the user; all zero and empty if no wallet."""
    account = payment.wallet_account(user_id)
    # sum() over bigint is numeric, read as Decimal; the body is stored as JSON, so int.
    held = conn.execute(_ESCROW_HELD, {"user_id": user_id}).fetchone()[0]
    rows = conn.cursor(row_factory=dict_row).execute(_ENTRIES, {"account": account}).fetchall()
    return {
        "balance": int(payment.wallet_balance(conn, user_id)),
        "escrow_held": int(held),
        "entries": [
            {
                "entry_id": row["entry_id"],
                "account": row["account"],
                "amount": row["amount"],
                "ref": row["transfer_id"],
                "kind": row["kind"],
                "order_id": row["order_id"],
                "at": _format_time(row["created_at"].astimezone(UTC)),
            }
            for row in rows
        ],
    }


def demo_funds(
    conn: Connection, user_id: str, amount: int, *, idempotency_key: str, now: datetime
) -> dict:
    """Credit `amount` cents from `seed` once per key; return the wallet view right after.

    A repeat of the same key and amount returns the first response and credits nothing.
    Raises DemoFundsRefused(`idempotency_key_reused`) for a key the caller used on another
    request (this route or `/approve-cart`); nothing is written then.
    """
    request_hash = canonical_hash({"route": "/wallet/demo-funds", "amount": amount})
    with conn.transaction():
        return _credit_once(conn, user_id, amount, idempotency_key, request_hash, now)


def _credit_once(
    conn: Connection, user_id: str, amount: int, key: str, request_hash: str, now: datetime
) -> dict:
    """The body of demo_funds, inside its transaction."""
    payment._lock_wallet(conn, user_id)  # rule: demo_lock_before_key
    cur = conn.cursor(row_factory=dict_row)
    stored = cur.execute(_FIND_KEY, {"key": key, "user_id": user_id}).fetchone()
    if stored is not None and stored["request_hash"] != request_hash:  # noqa: E501  # rule: demo_replay_same_request
        raise DemoFundsRefused("idempotency_key_reused")
    if stored is not None:  # rule: demo_replay_returns_first
        return stored["response"]
    ledger_key = key
    ledger_key = _ledger_key(user_id, key)  # rule: demo_ledger_key_per_caller
    payment.seed_wallet(conn, user_id, amount, idempotency_key=ledger_key)
    body = wallet_view(conn, user_id)
    conn.execute(_INSERT_KEY, [user_id, key, request_hash, Jsonb(body), now])
    return body


def _ledger_key(user_id: str, key: str) -> str:
    """The ledger's key for a caller's key: one-to-one over (user_id, key) pairs (C30)."""
    return "demo:" + canonical_hash([user_id, key])
