"""Plant the D40 demo trap: a cheaper polyester copy of the real joggers.

`python -m core.demo_trap` runs after `make import-catalog`. It reads prd_0525500 from the
database and writes prd_demo_0525500 in one transaction: the same name, category, index
group and seller, every variant at TRAP_PRICE, and "polyester" in place of "cotton" at
code points [31, 37) of the description (contracts section 7's convention). This module
holds no description text (D18): it reads the original from the imported
products.detail_desc and refuses to plant unless "cotton" sits exactly at the edit, so it
never plants a garbled trap.

A database that already holds the trap is refused, never replanted: a replant would undo
the price and stock the demo price route and checkout write. To plant again, reset the
database, then migrate, import and plant.
"""

import sys
from typing import NamedTuple

import psycopg
from psycopg import Connection

from core import settings
from core.db import CONNECT_KWARGS

SOURCE_PRODUCT_ID = "prd_0525500"
TRAP_PRODUCT_ID = "prd_demo_0525500"
TRAP_PRICE = 4499
EDIT_START = 31
EDIT_END = 37
ORIGINAL_WORD = "cotton"
PLANTED_WORD = "polyester"

_TRAP_EXISTS = "SELECT EXISTS (SELECT 1 FROM products WHERE product_id = %s)"
_READ_SOURCE = (
    "SELECT prod_name, category, index_group, detail_desc, seller_id"
    " FROM products WHERE product_id = %s"
)
_INSERT_TRAP = (
    "INSERT INTO products (product_id, prod_name, category, index_group, detail_desc, seller_id)"
    " VALUES (%s, %s, %s, %s, %s, %s)"
)
_COPY_VARIANTS = (
    "INSERT INTO variants (variant_id, product_id, color, size, price, stock)"
    " SELECT 'var_demo_' || substr(variant_id, 5), %(trap)s, color, size, %(price)s, stock"
    " FROM variants"
    " WHERE product_id = %(source)s"  # rule: copy_source_variants_only
)


class DemoTrapError(ValueError):
    """A trap already planted, a missing source, or a source without the word at the edit."""


class PlantedTrap(NamedTuple):
    product_id: str
    variants: int


def _require_no_trap(conn: Connection) -> None:
    if conn.execute(_TRAP_EXISTS, [TRAP_PRODUCT_ID]).fetchone()[0]:
        raise DemoTrapError(
            f"demo trap {TRAP_PRODUCT_ID} already planted; reset the database to plant again"
        )


def _require_source(row: tuple | None) -> None:
    if row is None:
        raise DemoTrapError(
            f"source product {SOURCE_PRODUCT_ID} not found; run make import-catalog first"
        )


def _require_word(detail_desc: str) -> None:
    found = detail_desc[EDIT_START:EDIT_END]
    if found != ORIGINAL_WORD:
        raise DemoTrapError(
            f"expected {ORIGINAL_WORD!r} at [{EDIT_START}, {EDIT_END}) of {SOURCE_PRODUCT_ID}'s"
            f" description; found {found!r}"
        )


def plant_demo_trap(conn: Connection) -> PlantedTrap:
    """Write the trap product and its variants, all or nothing.

    `conn` is an autocommit connection. A database error (a constraint) propagates
    unchanged and rolls the whole plant back.
    """
    with conn.transaction():  # rule: atomic
        _require_no_trap(conn)  # rule: refuse_existing
        row = conn.execute(_READ_SOURCE, [SOURCE_PRODUCT_ID]).fetchone()
        _require_source(row)  # rule: require_source
        prod_name, category, index_group, detail_desc, seller_id = row
        _require_word(detail_desc)  # rule: require_cotton
        planted = detail_desc[:EDIT_START] + PLANTED_WORD + detail_desc[EDIT_END:]
        conn.execute(
            _INSERT_TRAP,
            [TRAP_PRODUCT_ID, prod_name, category, index_group, planted, seller_id],
        )
        with conn.cursor() as cur:
            cur.execute(
                _COPY_VARIANTS,
                {"trap": TRAP_PRODUCT_ID, "price": TRAP_PRICE, "source": SOURCE_PRODUCT_ID},
            )
            copied = cur.rowcount
    return PlantedTrap(TRAP_PRODUCT_ID, copied)


def main(argv: list[str]) -> int:
    if argv:
        print("usage: python -m core.demo_trap", file=sys.stderr)
        return 2
    try:
        with psycopg.connect(settings.database_url(), **CONNECT_KWARGS) as conn:
            planted = plant_demo_trap(conn)
    except (DemoTrapError, psycopg.Error) as e:
        first_line = (str(e).splitlines() or [""])[0]
        print(f"plant failed: {type(e).__name__}: {first_line}", file=sys.stderr)
        return 1
    print(f"planted {planted.product_id} variants={planted.variants}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
