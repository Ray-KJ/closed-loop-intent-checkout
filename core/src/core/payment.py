"""Wallets, the double-entry ledger and escrow, as functions inside the caller's transaction.

Checkout debits the wallet into escrow in the same transaction that moves the mandate to
FULFILLING (D4, contracts §4), so nothing here opens, commits or rolls back a transaction:
every function that writes calls require_transaction(conn) first and raises
NotInTransactionError outside `with conn.transaction():` (D13). A refusal raises
PaymentRejected, which rolls back everything the caller did in that block (fail closed).

Money is integer SGD cents (contracts Conventions). Every movement is one ledger_transfers
row and two ledger_entries: -amount on the source account, +amount on the destination
(contracts §6). Balances are sums of entries, never stored (D12); the database refuses to
change or remove ledger rows. Accounts: wallet:<user_id>, escrow, seller:<seller_id>,
stripe_in (top-ups, D11) and seed (the demo fallback, proposal C16).

Lines marked `# rule:` are each guarded by a deletion test.
"""

from enum import StrEnum

from psycopg import Connection, sql

from core.db import require_transaction

ESCROW = "escrow"
STRIPE_IN = "stripe_in"
SEED = "seed"

_INSERT_TRANSFER = (
    "INSERT INTO ledger_transfers (kind, order_id, idempotency_key) VALUES (%s, %s, %s)"
    " RETURNING transfer_id"
)
_INSERT_ENTRY = "INSERT INTO ledger_entries (transfer_id, account, amount) VALUES (%s, %s, %s)"
_CREATE_WALLET = "INSERT INTO wallets (user_id) VALUES (%s) ON CONFLICT DO NOTHING"
_LOCK_WALLET = "SELECT user_id FROM wallets WHERE user_id = %s FOR UPDATE"  # rule: wallet_lock
# The stored transfer for a key, with its credited (positive) entry.
_FIND_KEY = sql.SQL(
    "SELECT t.transfer_id, t.kind, e.account, e.amount FROM ledger_transfers t"
    " LEFT JOIN ledger_entries e ON e.transfer_id = t.transfer_id"
)
_FIND_KEY += sql.SQL(" AND e.amount > 0")  # rule: replay_credited_leg
# Without the filter above, the debit leg sorts first, so a replay can never match by luck.
_FIND_KEY += sql.SQL(" WHERE t.idempotency_key = %s ORDER BY e.amount")
_INSERT_HOLD = (
    "INSERT INTO escrow_holds (order_id, buyer_user_id, seller_id, amount, transfer_id)"
    " VALUES (%s, %s, %s, %s, %s)"
)
_LOCK_HOLD = (
    "SELECT buyer_user_id, seller_id, amount FROM escrow_holds WHERE order_id = %s FOR UPDATE"
)
# The §6 escrow status each settlement kind leaves behind.
_SETTLED_STATUS = {"release": "RELEASED", "refund": "REFUNDED"}
_SETTLEMENT = sql.SQL("SELECT kind FROM ledger_transfers WHERE order_id = %s")
_SETTLEMENT += sql.SQL(" AND kind IN ('release', 'refund')")  # rule: settlement_kinds


class Reason(StrEnum):
    """Why a money movement was refused."""

    INSUFFICIENT_FUNDS = "insufficient_funds"
    IDEMPOTENCY_KEY_REUSED = "idempotency_key_reused"
    ORDER_ALREADY_HELD = "order_already_held"
    NOT_HELD = "not_held"
    ALREADY_SETTLED = "already_settled"


class PaymentRejected(Exception):
    """A money movement was refused. Deliberately not a ValueError or TypeError, so a
    programming error (a float amount) is never caught as a refusal."""

    def __init__(self, reason: Reason) -> None:
        super().__init__(reason.value)
        self.reason = reason


def wallet_account(user_id: str) -> str:
    return f"wallet:{user_id}"


def seller_account(seller_id: str) -> str:
    return f"seller:{seller_id}"


def balance(conn: Connection, account: str) -> int:
    """The sum of the account's ledger entries, 0 if none. Read-only."""
    query = sql.SQL("SELECT coalesce(sum(amount), 0) FROM ledger_entries")
    query += sql.SQL(" WHERE account = %s")  # rule: balance_per_account
    return conn.execute(query, [account]).fetchone()[0]


def wallet_balance(conn: Connection, user_id: str) -> int:
    return balance(conn, wallet_account(user_id))


def escrow_status(conn: Connection, order_id: str) -> str | None:
    """None if the order has no hold; RELEASED or REFUNDED once settled; else HELD.

    Derived from the ledger, never stored (contracts §6 `escrow`). Read-only.
    """
    if conn.execute("SELECT 1 FROM escrow_holds WHERE order_id = %s", [order_id]).fetchone():
        row = conn.execute(_SETTLEMENT, [order_id]).fetchone()
        return _SETTLED_STATUS[row[0]] if row else "HELD"
    return None


def _check_amount(amount: object) -> None:
    """Integer cents above zero. A bool, float or string is a bug upstream, not a refusal."""
    if type(amount) is not int:  # rule: amount_is_int
        raise TypeError(f"amount must be an int of cents, got {amount!r}")
    if amount <= 0:  # rule: amount_positive
        raise ValueError(f"amount must be positive cents, got {amount}")


def _lock_wallet(conn: Connection, user_id: str) -> None:
    """Create the wallet row if missing, then lock it, so movements on one wallet take turns."""
    conn.execute(_CREATE_WALLET, [user_id])
    conn.execute(_LOCK_WALLET, [user_id])


def _transfer(
    conn: Connection,
    kind: str,
    from_account: str,
    to_account: str,
    amount: int,
    *,
    order_id: str | None = None,
    idempotency_key: str | None = None,
) -> int:
    """One transfer row and its two entries; returns transfer_id."""
    transfer_id = conn.execute(_INSERT_TRANSFER, [kind, order_id, idempotency_key]).fetchone()[0]
    conn.execute(_INSERT_ENTRY, [transfer_id, from_account, -amount])
    conn.execute(_INSERT_ENTRY, [transfer_id, to_account, amount])  # rule: credit_leg
    return transfer_id


def _replay(existing: tuple, kind: str, user_id: str, amount: int) -> int:
    """The original transfer_id if the stored transfer is this same movement; else refuse.

    Credits and seeds share one key space, so the kind is compared too: a seed's key can't
    be replayed as a top-up.
    """
    transfer_id, stored_kind, account, stored_amount = existing
    if stored_kind != kind:  # rule: replay_same_kind
        raise PaymentRejected(Reason.IDEMPOTENCY_KEY_REUSED)
    if stored_amount != amount:  # rule: replay_same_amount
        raise PaymentRejected(Reason.IDEMPOTENCY_KEY_REUSED)
    if account != wallet_account(user_id):  # rule: replay_same_wallet
        raise PaymentRejected(Reason.IDEMPOTENCY_KEY_REUSED)
    return transfer_id


def _credit(
    conn: Connection, kind: str, source: str, user_id: str, amount: int, idempotency_key: str
) -> int:
    require_transaction(conn)  # rule: credit_in_transaction
    _check_amount(amount)
    _lock_wallet(conn, user_id)
    existing = conn.execute(_FIND_KEY, [idempotency_key]).fetchone()
    if existing is not None:  # rule: credit_idempotent
        return _replay(existing, kind, user_id, amount)
    return _transfer(
        conn, kind, source, wallet_account(user_id), amount, idempotency_key=idempotency_key
    )


def credit_wallet(conn: Connection, user_id: str, amount: int, *, idempotency_key: str) -> int:
    """stripe_in → wallet:<user_id>. A repeated key returns the first transfer_id (D11)."""
    return _credit(conn, "credit", STRIPE_IN, user_id, amount, idempotency_key)


def seed_wallet(conn: Connection, user_id: str, amount: int, *, idempotency_key: str) -> int:
    """seed → wallet:<user_id>: the demo-fallback balance (D11, proposal C16)."""
    return _credit(conn, "seed", SEED, user_id, amount, idempotency_key)


def _hold_exists(conn: Connection, order_id: str) -> bool:
    row = conn.execute("SELECT 1 FROM escrow_holds WHERE order_id = %s", [order_id]).fetchone()
    return row is not None


def hold(
    conn: Connection, *, order_id: str, buyer_user_id: str, seller_id: str, amount: int
) -> int:
    """wallet:<buyer> → escrow for the order total checkout priced (cents); one per order.

    The balance is read after the wallet lock, so concurrent holds take turns and the
    second sees the first's entries. A balance equal to the amount is enough.
    """
    require_transaction(conn)  # rule: hold_in_transaction
    _check_amount(amount)
    _lock_wallet(conn, buyer_user_id)
    if _hold_exists(conn, order_id):  # rule: one_hold_per_order
        raise PaymentRejected(Reason.ORDER_ALREADY_HELD)
    if wallet_balance(conn, buyer_user_id) < amount:  # rule: no_overdraft
        raise PaymentRejected(Reason.INSUFFICIENT_FUNDS)
    transfer_id = _transfer(
        conn, "hold", wallet_account(buyer_user_id), ESCROW, amount, order_id=order_id
    )
    conn.execute(_INSERT_HOLD, [order_id, buyer_user_id, seller_id, amount, transfer_id])
    return transfer_id


def _settled(conn: Connection, order_id: str) -> bool:
    return conn.execute(_SETTLEMENT, [order_id]).fetchone() is not None


def _settle(conn: Connection, order_id: str, kind: str) -> int:
    """Move the whole held amount out of escrow, once per order: release or refund."""
    require_transaction(conn)  # rule: settle_in_transaction
    row = conn.execute(_LOCK_HOLD, [order_id]).fetchone()
    if row is None:  # rule: settle_needs_hold
        raise PaymentRejected(Reason.NOT_HELD)
    if _settled(conn, order_id):  # rule: settle_once
        raise PaymentRejected(Reason.ALREADY_SETTLED)
    buyer_user_id, seller_id, amount = row
    to_account = seller_account(seller_id) if kind == "release" else wallet_account(buyer_user_id)
    return _transfer(conn, kind, ESCROW, to_account, amount, order_id=order_id)


def release(conn: Connection, order_id: str) -> int:
    """escrow → seller:<seller_id> for the held amount."""
    return _settle(conn, order_id, "release")


def refund(conn: Connection, order_id: str) -> int:
    """escrow → wallet:<buyer> for the held amount."""
    return _settle(conn, order_id, "refund")
