"""The demo trap: one copy of the source joggers, cheaper, with one word swapped (D40).

Every test inserts small invented rows (no H&M text, D18) on the branch test database,
truncating the catalog tables first. The real catalog is checked only in acceptance.
"""

import os
import subprocess
import sys

import psycopg
import pytest

from core.db import CONNECT_KWARGS
from core.demo_trap import TRAP_PRODUCT_ID, DemoTrapError, PlantedTrap, plant_demo_trap

SOURCE_ID = "prd_0525500"
# "cotton" at [31, 37), and once more later, so replacing every "cotton" shows up.
SOURCE_TEXT = "Invented joggers, a test-only, cotton blend; spare cotton cord in the pocket."
# "cotton" one place early, at [30, 36).
EARLY_TEXT = "Invented joggers, a test-only cotton blend with a cotton tag."

SELLERS = [("sel_01", "Seller One"), ("sel_03", "Seller Three")]
OTHER_PRODUCT = ("prd_0000002", "Plain Tee", "T-shirt", "Menswear", "Plain tee.", "sel_01")
OTHER_VARIANTS = [
    ("var_0000002_S", "prd_0000002", "White", "S", 999, 1),
    ("var_0000002_M", "prd_0000002", "White", "M", 999, 2),
]
# Out of ID order, with distinct colours and stocks, so a mixed-up copy shows.
SOURCE_VARIANTS = [
    ("var_0525500003_S", SOURCE_ID, "Dark Blue", "S", 4999, 9),
    ("var_0525500001_M", SOURCE_ID, "Black", "M", 4999, 0),
    ("var_0525500003_M", SOURCE_ID, "Dark Blue", "M", 4999, 4),
]

INSERT_PRODUCT = (
    "INSERT INTO products (product_id, prod_name, category, index_group, detail_desc, seller_id)"
    " VALUES (%s, %s, %s, %s, %s, %s)"
)
INSERT_VARIANT = (
    "INSERT INTO variants (variant_id, product_id, color, size, price, stock)"
    " VALUES (%s, %s, %s, %s, %s, %s)"
)


@pytest.fixture
def conn(test_database_url):
    c = psycopg.connect(test_database_url, **CONNECT_KWARGS)
    try:
        c.execute("TRUNCATE sellers, products, variants")
        yield c
    finally:
        c.close()


def _insert_catalog(conn, source_text=SOURCE_TEXT, with_source=True):
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO sellers (seller_id, name) VALUES (%s, %s)", SELLERS)
        cur.execute(INSERT_PRODUCT, OTHER_PRODUCT)
        cur.executemany(INSERT_VARIANT, OTHER_VARIANTS)
        if with_source:
            cur.execute(
                INSERT_PRODUCT,
                (SOURCE_ID, "Test jogger", "Trousers", "Divided", source_text, "sel_03"),
            )
            cur.executemany(INSERT_VARIANT, SOURCE_VARIANTS)


def _trap_exists(conn):
    return conn.execute(
        "SELECT EXISTS (SELECT 1 FROM products WHERE product_id = %s)", [TRAP_PRODUCT_ID]
    ).fetchone()[0]


def _assert_no_trap(conn):
    assert not _trap_exists(conn), "trap present before planting"


def _failure(conn):
    """The exception plant_demo_trap raises, or None."""
    try:
        plant_demo_trap(conn)
    except Exception as e:
        return e
    return None


def _trap_prices(conn):
    return dict(
        conn.execute(
            "SELECT variant_id, price FROM variants WHERE product_id = %s", [TRAP_PRODUCT_ID]
        ).fetchall()
    )


def _description(conn, product_id):
    return conn.execute(
        "SELECT detail_desc FROM products WHERE product_id = %s", [product_id]
    ).fetchone()[0]


def _run_cli(database_url):
    return subprocess.run(
        [sys.executable, "-m", "core.demo_trap"],
        env={**os.environ, "DATABASE_URL": database_url},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_trap_copies_source_except_ids_price_and_word(conn):
    _insert_catalog(conn)
    _assert_no_trap(conn)
    assert SOURCE_TEXT[31:37] == "cotton"

    planted = plant_demo_trap(conn)

    product = (
        "SELECT to_jsonb(p) - 'product_id' - 'detail_desc' - 'search'"
        " FROM products p WHERE product_id = %s"
    )
    assert (
        conn.execute(product, [TRAP_PRODUCT_ID]).fetchone()
        == conn.execute(product, [SOURCE_ID]).fetchone()
    ), "trap product differs from the source beyond id and description"
    variants = (
        "SELECT (to_jsonb(v) - 'variant_id' - 'product_id' - 'price')::text"
        " FROM variants v WHERE product_id = %s"
    )
    assert sorted(conn.execute(variants, [TRAP_PRODUCT_ID]).fetchall()) == sorted(
        conn.execute(variants, [SOURCE_ID]).fetchall()
    ), "trap variants are not a copy of the source's variants"
    assert _trap_prices(conn) == {
        "var_demo_0525500003_S": 4499,
        "var_demo_0525500001_M": 4499,
        "var_demo_0525500003_M": 4499,
    }, "trap variant ids or prices are wrong"
    assert planted == PlantedTrap("prd_demo_0525500", 3)


def test_planted_text_is_the_edit_only(conn):
    _insert_catalog(conn)
    _assert_no_trap(conn)

    plant_demo_trap(conn)

    text = _description(conn, TRAP_PRODUCT_ID)
    assert (
        text == SOURCE_TEXT[:31] + "polyester" + SOURCE_TEXT[37:] and text[31:40] == "polyester"
    ), "trap description is not the source with the one word swapped"


def test_second_plant_refuses_and_keeps_trap(conn):
    _insert_catalog(conn)
    _assert_no_trap(conn)
    plant_demo_trap(conn)
    conn.execute("UPDATE variants SET price = 3999 WHERE product_id = %s", [TRAP_PRODUCT_ID])

    err = _failure(conn)

    assert err is not None, "no error raised"
    assert isinstance(err, DemoTrapError), f"wrong error: {type(err).__name__}"
    assert "already planted" in str(err)
    prices = _trap_prices(conn)
    assert len(prices) == 3
    assert set(prices.values()) == {3999}


def test_plant_refuses_word_not_at_edit(conn):
    _insert_catalog(conn, source_text=EARLY_TEXT)
    _assert_no_trap(conn)
    assert "cotton" in EARLY_TEXT and EARLY_TEXT[31:37] != "cotton"

    err = _failure(conn)

    assert err is not None, "no error raised"
    assert isinstance(err, DemoTrapError), f"wrong error: {type(err).__name__}"
    assert "cotton" in str(err)
    assert not _trap_exists(conn), "refused plant left a trap row"


def test_plant_refuses_missing_source(conn):
    _insert_catalog(conn, with_source=False)
    _assert_no_trap(conn)

    err = _failure(conn)

    assert err is not None, "no error raised"
    assert isinstance(err, DemoTrapError), f"wrong error: {type(err).__name__}"
    assert "not found" in str(err) and "prd_0525500" in str(err)
    assert not _trap_exists(conn), "refused plant left a trap row"


def test_failed_plant_leaves_no_rows(conn):
    _insert_catalog(conn)
    _assert_no_trap(conn)
    # Owned by another product, so the variant copy collides after the product insert.
    conn.execute(
        INSERT_VARIANT,
        ("var_demo_0525500003_M", "prd_0000002", "White", "L", 999, 1),
    )

    err = _failure(conn)

    assert (
        isinstance(err, psycopg.errors.UniqueViolation)
        and err.diag.constraint_name == "variants_pkey"
    ), f"wrong error: {type(err).__name__}"
    assert not _trap_exists(conn), "failed plant left rows behind"


def test_cli_plants_and_prints_count(conn, test_database_url):
    _insert_catalog(conn)
    _assert_no_trap(conn)

    result = _run_cli(test_database_url)

    assert result.returncode == 0, result.stderr
    assert result.stdout == "planted prd_demo_0525500 variants=3\n"
    assert len(_trap_prices(conn)) == 3


def test_cli_refusal_exits_1(conn, test_database_url):
    _insert_catalog(conn)
    _assert_no_trap(conn)
    plant_demo_trap(conn)

    result = _run_cli(test_database_url)

    assert result.returncode == 1, result.stdout
    assert "plant failed: DemoTrapError" in result.stderr
    assert "already planted" in result.stderr
    assert "Traceback" not in result.stderr
