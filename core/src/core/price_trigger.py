"""The price trigger: set a variant's price, and on a drop start a run for every watching
mandate whose slot fits (contracts §4 "Watching", D39, D40).

set_variant_price locks the variant, stores the new price, and starts a `price_drop` run
for each mandate, of any user, that is watching and has a slot of the variant's product's
category whose `max_price` is null or at least the new price. A slot with no category
never fits (C24). A rise or an unchanged price starts nothing. A mandate with a run in
progress is not watching, so it is skipped; an expired one is skipped too, and its status
is not written. There is no stock condition. Everything runs in one transaction, and each
run's insert is its own savepoint, so a run refused by a racing request skips only that
mandate. Runs start in the mandates' creation order.

Lines marked `# rule:` are each guarded by a deletion test.
"""

from collections.abc import Mapping
from datetime import datetime

from psycopg import Connection
from psycopg.rows import dict_row

from core import intents, runs

_LOCK_VARIANT = (
    "SELECT v.price, v.product_id, p.category FROM variants v"
    " JOIN products p ON p.product_id = v.product_id"
    " WHERE v.variant_id = %s FOR UPDATE OF v"
)
_ALL_MANDATES = f"SELECT {intents._COLUMNS} FROM mandates ORDER BY created_at, intent_id"


class VariantNotFound(LookupError):
    """No variant has this id."""


def set_variant_price(conn: Connection, variant_id: str, price: int, *, now: datetime) -> dict:
    """Store the variant's new price and start a run for every fitting watching mandate.

    Returns the variant, its product, the previous and new prices, and every run started
    as `{intent_id, run_id, user_id}`. Raises VariantNotFound; nothing is written then.
    """
    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        row = cur.execute(_LOCK_VARIANT, [variant_id]).fetchone()
        if row is None:  # rule: price_unknown_variant
            raise VariantNotFound(variant_id)
        previous_price, category = row["price"], row["category"]
        conn.execute("UPDATE variants SET price = %s WHERE variant_id = %s", [price, variant_id])  # noqa: E501  # rule: store_price
        mandates = cur.execute(_ALL_MANDATES).fetchall()
        mandates = [] if price >= previous_price else mandates  # rule: rise_starts_none
        mandates = [m for m in mandates if intents.watching(conn, m, now=now)]  # noqa: E501  # rule: drop_only_watching
        mandates = [
            m for m in mandates if any(_slot_fits(s["hard"], category, price) for s in m["slots"])
        ]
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
