"""Carts: price a pick from the database, store a checked cart, read the newest one
(contracts §2, §4, D14).

price_cart builds the section 2 cart from an agent's pick: it reads every price, product and
seller from the catalog and ignores any price the pick carries. With `lock=True` the variant
rows are read `FOR SHARE`, so no price or stock changes until the caller's transaction ends;
checkout uses that to price the cart again inside its transaction. record_check stores a cart
and its verdict as the mandate's newest cart, and writes `checkout_hash` only for an
autonomous pass. latest_cart is package-internal.

failed_products names the products a mandate's earlier runs failed, which every run leaves
out of the search results it sends the agent (C23): a product is named when one of its own
rows about the product (`<slot>.hard.category`, `<slot>.soft.*`) was `fail` in a stored
cart of that mandate. Rows about the variant or the price, and the cart-wide rows, never
name one (a price fail would hide a product for good, when the price is what a watch waits
on).

Lines marked `# rule:` are each guarded by a deletion test.
"""

from collections.abc import Sequence
from datetime import datetime

from psycopg import Connection, sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from core.canonical import canonical_hash
from core.db import require_transaction

_READ_SLOTS = "SELECT slots FROM mandates WHERE intent_id = %s"
_READ_VARIANTS = sql.SQL(
    "SELECT v.variant_id, v.product_id, v.price, p.seller_id FROM variants v"
    " JOIN products p ON p.product_id = v.product_id WHERE v.variant_id = ANY(%s)"
)
_INSERT_CART = (
    "INSERT INTO carts (intent_id, cart, cart_hash, verdict, created_at)"
    " VALUES (%s, %s, %s, %s, %s)"
)
_READ_MODE = "SELECT mode FROM mandates WHERE intent_id = %s"
_STORE_HASH = "UPDATE mandates SET checkout_hash = %s WHERE intent_id = %s"
_LATEST_CART = (
    "SELECT cart, cart_hash, verdict, cart_seq FROM carts WHERE intent_id = %s"
    " ORDER BY cart_seq DESC"  # rule: latest_cart_first
    " LIMIT 1"
)

_ALL_CARTS = "SELECT intent_id, cart, verdict FROM carts ORDER BY cart_seq"


class UnknownVariant(LookupError):
    """A picked variant is not in the catalog."""


def price_cart(
    conn: Connection, intent_id: str, items: Sequence[dict], *, lock: bool = False
) -> dict:
    """The section 2 cart for a pick `[{"slot", "variant_id", "qty"}]`; other keys are ignored.

    Precondition: the pick already passed `check_pick` (one seller, every slot once). Items
    come out in the order of their slots in the mandate. Raises UnknownVariant for a variant
    not in the catalog, and NotInTransactionError for `lock=True` outside a transaction.
    """
    if lock:
        require_transaction(conn)
    cur = conn.cursor(row_factory=dict_row)
    slots = cur.execute(_READ_SLOTS, [intent_id]).fetchone()["slots"]
    position = {slot["id"]: i for i, slot in enumerate(slots)}
    query = _READ_VARIANTS
    query += sql.SQL(" FOR SHARE OF v" if lock else "")  # rule: variant_lock
    found = {
        row["variant_id"]: row
        for row in cur.execute(query, [[item["variant_id"] for item in items]]).fetchall()
    }
    built = []
    for item in items:
        variant = found.get(item["variant_id"])
        if variant is None:
            raise UnknownVariant(item["variant_id"])
        built.append(
            {
                "slot": item["slot"],
                "variant_id": item["variant_id"],
                "product_id": variant["product_id"],
                "qty": item["qty"],
                "unit_price": variant["price"],
            }
        )
    built.sort(key=lambda built_item: position[built_item["slot"]])  # rule: items_in_slot_order
    return {
        "intent_id": intent_id,
        "seller_id": found[built[0]["variant_id"]]["seller_id"],
        "items": built,
        "total": sum(item["unit_price"] * item["qty"] for item in built),
        "currency": "SGD",
    }


def record_check(
    conn: Connection, intent_id: str, cart: dict, verdict: dict, *, now: datetime
) -> str:
    """Store the cart and its verdict as the mandate's newest cart; return its `cart_hash`.

    Also writes `mandates.checkout_hash` when the mandate is autonomous and the verdict is a
    pass (contracts §2), and never otherwise. It checks nothing else: the gate rechecks
    everything at payment. A missing mandate raises psycopg's ForeignKeyViolation.
    """
    cart_hash = canonical_hash(cart)
    with conn.transaction():
        conn.execute(_INSERT_CART, [intent_id, Jsonb(cart), cart_hash, Jsonb(verdict), now])
        mode = conn.execute(_READ_MODE, [intent_id]).fetchone()[0]
        writes_hash = True
        writes_hash = (
            mode == "autonomous" and verdict["overall"] == "pass"
        )  # rule: hash_on_autonomous_pass  # noqa: E501
        if writes_hash:
            conn.execute(_STORE_HASH, [cart_hash, intent_id])
    return cart_hash


def latest_cart(conn: Connection, intent_id: str) -> dict | None:
    """The mandate's cart with the highest `cart_seq`: cart, cart_hash, verdict, cart_seq."""
    return conn.cursor(row_factory=dict_row).execute(_LATEST_CART, [intent_id]).fetchone()


def failed_products(conn: Connection, intent_id: str) -> list[str]:
    """The product ids, each once and sorted, that a stored cart of this mandate failed on a
    row about the product itself. A cart with no verdict names none. Never raises for a
    verdict's content; database errors propagate."""
    rows = conn.cursor(row_factory=dict_row).execute(_ALL_CARTS).fetchall()
    rows = [r for r in rows if r["intent_id"] == intent_id]  # rule: leave_out_per_mandate
    failed = set()
    for row in rows:
        if row["verdict"] is None:
            continue
        verdict_rows = _verdict_rows(row["verdict"])
        for item in row["cart"]["items"]:
            prefix = f"{item['slot']}."
            found = [r for r in verdict_rows if r["constraint"].startswith(prefix)]
            found = [r for r in found if r["result"] == "fail"]  # rule: leave_out_only_fail
            found = [r for r in found if _about_product(r["constraint"], prefix)]  # noqa: E501  # rule: leave_out_product_rows
            if found:
                failed.add(item["product_id"])
    return sorted(failed)


def _verdict_rows(verdict: object) -> list[dict]:
    """The verdict's rows that name a constraint and carry a result; `[]` for any other shape."""
    if not isinstance(verdict, dict) or not isinstance(verdict.get("constraints"), list):
        return []
    return [
        r
        for r in verdict["constraints"]
        if isinstance(r, dict) and isinstance(r.get("constraint"), str) and "result" in r
    ]


def _about_product(constraint: str, prefix: str) -> bool:
    """Whether an item's row is about the product itself: its category or a soft constraint."""
    rest = constraint.removeprefix(prefix)
    return rest == "hard.category" or rest.startswith("soft.")
