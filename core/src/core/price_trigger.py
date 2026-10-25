"""The price trigger: set a variant's price, and on a drop start a run for every watching
mandate whose slot fits (contracts §4 "Watching", D39, D40).

set_variant_price stores the new price and starts a `price_drop` run for each mandate, of
any user, that is watching and has a slot of the variant's product's category whose
`max_price` is null or at least the new price. A slot with no category never fits (C24). A
rise or an unchanged price starts nothing. A mandate with a run in progress is not
watching, so it is skipped; an expired one is skipped too, and its status is not written.
There is no stock condition. Everything runs in one transaction, and each run's insert is
its own savepoint, so a run refused by a racing request skips only that mandate. Runs start
in the mandates' creation order.

The lock order is checkout's: mandates, then the variant (C27). The candidates (not
terminal, a slot fits at the new price; slot fit needs only the category and the new price)
are read unlocked, then locked FOR KEY SHARE in creation order, and only then is the
variant locked and its previous price read. FOR KEY SHARE is the weakest lock that waits
for checkout's FOR UPDATE on a mandate; the runs foreign key takes the same lock later
anyway. Watching is decided again on the locked rows, which is sound because every status
writer takes FOR UPDATE on the mandate first. A rise takes the mandate locks too, for the
length of the transaction.

Lines marked `# rule:` are each guarded by a deletion test.
"""

from collections.abc import Mapping
from datetime import datetime

from psycopg import Connection, sql
from psycopg.rows import dict_row

from core import intents, runs
from core.checkout_gate import TERMINAL_STATES

_READ_VARIANT = (
    "SELECT v.product_id, p.category FROM variants v"
    " JOIN products p ON p.product_id = v.product_id WHERE v.variant_id = %s"
)
_LOCK_VARIANT = "SELECT price FROM variants WHERE variant_id = %s FOR UPDATE"
_ALL_MANDATES = f"SELECT {intents._COLUMNS} FROM mandates ORDER BY created_at, intent_id"
_LOCK_MANDATES = sql.SQL(
    f"SELECT {intents._COLUMNS} FROM mandates WHERE intent_id = ANY(%s)"
    " ORDER BY created_at, intent_id"  # rule: drop_lock_order
)
_LOCK_MANDATES += sql.SQL(" FOR KEY SHARE")  # rule: drop_locks_mandates_first


class VariantNotFound(LookupError):
    """No variant has this id."""


def set_variant_price(conn: Connection, variant_id: str, price: int, *, now: datetime) -> dict:
    """Store the variant's new price and start a run for every fitting watching mandate.

    Returns the variant, its product, the previous and new prices, and every run started
    as `{intent_id, run_id, user_id}`. Raises VariantNotFound; nothing is written then.
    """
    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        row = cur.execute(_READ_VARIANT, [variant_id]).fetchone()
        if row is None:  # rule: price_unknown_variant
            raise VariantNotFound(variant_id)
        category = row["category"]
        # No watching filter before the lock: every fitting candidate is locked, and the
        # check after the variant lock decides watching (drop_locks_every_candidate).
        candidates = cur.execute(_ALL_MANDATES).fetchall()
        candidates = [m for m in candidates if m["status"] not in TERMINAL_STATES]  # noqa: E501  # rule: drop_skips_terminal
        candidates = [
            m for m in candidates if any(_slot_fits(s["hard"], category, price) for s in m["slots"])
        ]
        locked = cur.execute(_LOCK_MANDATES, [[m["intent_id"] for m in candidates]]).fetchall()
        previous_price = cur.execute(_LOCK_VARIANT, [variant_id]).fetchone()["price"]
        conn.execute("UPDATE variants SET price = %s WHERE variant_id = %s", [price, variant_id])  # noqa: E501  # rule: store_price
        mandates = locked  # rule: drop_rechecks_after_lock
        mandates = [] if price >= previous_price else mandates  # rule: rise_starts_none
        mandates = [m for m in mandates if intents.watching(conn, m, now=now)]  # noqa: E501  # rule: drop_only_watching
        started = []
        for m in mandates:
            try:
                run_id = runs.start_run(conn, m["intent_id"], trigger="price_drop", now=now)
            except runs.RunInProgress:
                continue
            started.append({"intent_id": m["intent_id"], "run_id": run_id, "user_id": m["user_id"]})
    return {
        "variant_id": variant_id,
        "product_id": row["product_id"],
        "previous_price": previous_price,
        "price": price,
        "started": started,
    }


def _slot_fits(hard: Mapping, category: str, price: int) -> bool:
    """Whether a slot's hard constraints take the variant at its new price."""
    checks = [
        hard["category"] == category,  # rule: drop_same_category
        hard["max_price"] is None or hard["max_price"] >= price,  # rule: drop_under_max_price
    ]
    return all(checks)
