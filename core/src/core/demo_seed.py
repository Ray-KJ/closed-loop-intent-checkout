"""Seed the demo users' wallets: SGD 200 each for usr_01 to usr_03, once (D38, proposal C16).

`python -m core.demo_seed` runs after `make migrate`. It credits each demo user from the
ledger's `seed` account, so demo money never looks like a Stripe top-up, all in one
transaction. Each credit carries a fixed key per user, and the ledger refuses a second
credit under the same key (D11), so a second run replays the first and credits nothing.
A run after DEMO_BALANCE changed is refused (`idempotency_key_reused`): reset the database
to seed a new amount.

The seed credits once; it never tops a wallet back up. A rehearsal that spent money is put
right by `make demo-reset`, which seeds an empty ledger.

Lines marked `# rule:` are each guarded by a deletion test.
"""

import sys

import psycopg
from psycopg import Connection

from core import payment, settings
from core.db import CONNECT_KWARGS

DEMO_USERS = ("usr_01", "usr_02", "usr_03")
DEMO_BALANCE = 20000
SEED_KEY_PREFIX = "demo_seed:"


def seed_demo_funds(conn: Connection) -> dict[str, int]:
    """Credit each demo user DEMO_BALANCE cents once; return their balances after.

    `conn` is an autocommit connection. A refusal (`PaymentRejected`) or a database error
    (the demo users missing) propagates unchanged and rolls the whole seed back.
    """
    with conn.transaction():
        for user_id in DEMO_USERS:
            key = None
            key = SEED_KEY_PREFIX + user_id  # rule: seed_key_fixed
            payment.seed_wallet(conn, user_id, DEMO_BALANCE, idempotency_key=key)
        # sum() over bigint is numeric, read as Decimal.
        return {user_id: int(payment.wallet_balance(conn, user_id)) for user_id in DEMO_USERS}


def main(argv: list[str]) -> int:
    if argv:
        print("usage: python -m core.demo_seed", file=sys.stderr)
        return 2
    try:
        with psycopg.connect(settings.database_url(), **CONNECT_KWARGS) as conn:
            balances = seed_demo_funds(conn)
    except (payment.PaymentRejected, psycopg.Error) as e:
        first_line = (str(e).splitlines() or [""])[0]
        print(f"seed failed: {type(e).__name__}: {first_line}", file=sys.stderr)
        return 1
    print("seeded " + " ".join(f"{user_id}={cents}" for user_id, cents in balances.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
