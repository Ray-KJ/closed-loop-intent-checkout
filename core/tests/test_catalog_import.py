"""The catalog importer: CSV in, three tables out, all or nothing (D8, D24).

Every test writes small invented CSVs under tmp_path in H&M's layout (no H&M text, D18)
and runs on the branch test database, truncating the catalog tables first. The real
files are checked only in acceptance.
"""

import csv
import os
import subprocess
import sys

import psycopg
import pytest

from core.catalog_import import CatalogImportError, ImportCounts, import_catalog
from core.db import CONNECT_KWARGS

SELLER_HEADER = ["seller_id", "name"]
PRODUCT_HEADER = [
    "product_id",
    "prod_name",
    "category",
    "index_group",
    "detail_desc",
    "seller_id",
    "image_path",
]
VARIANT_HEADER = [
    "variant_id",
    "article_id",
    "product_id",
    "color",
    "size",
    "price",
    "stock",
    "image_path",
]

# Written out of ID order, so a test that sorts proves content and not file order.
SELLERS = [["sel_02", "Seller Two"], ["sel_01", "Seller One"]]
PRODUCTS = [
    ["prd_0000003", "Jersey Dress", "Dress", "Ladieswear", "Short dress.", "sel_02", "a.jpg"],
    ["prd_0000001", "Relaxed Joggers", "Trousers", "Divided", "Joggers, soft.", "sel_01", "b.jpg"],
    ["prd_0000002", "Cotton Tee", "T-shirt", "Menswear", "Plain tee.", "sel_01", "c.jpg"],
]
VARIANTS = [
    ["var_0000003_M", "0000003001", "prd_0000003", "Black", "M", "3999", "1", "a.jpg"],
    ["var_0000001_S", "0000001001", "prd_0000001", "Dark Blue", "S", "4999", "3", "b.jpg"],
    ["var_0000001_M", "0000001001", "prd_0000001", "Dark Blue", "M", "4999", "5", "b.jpg"],
    ["var_0000002_S", "0000002001", "prd_0000002", "White", "S", "999", "0", "c.jpg"],
    ["var_0000002_M", "0000002001", "prd_0000002", "White", "M", "999", "10", "c.jpg"],
    ["var_0000002_L", "0000002001", "prd_0000002", "White", "L", "999", "2", "c.jpg"],
]

SELLER_ROWS = [tuple(r) for r in SELLERS]
PRODUCT_ROWS = [tuple(r[:6]) for r in PRODUCTS]
VARIANT_ROWS = [(r[0], r[2], r[3], r[4], int(r[5]), int(r[6])) for r in VARIANTS]


def _write_csv(path, header, rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def _write_catalog(
    directory,
    sellers=SELLERS,
    products=PRODUCTS,
    variants=VARIANTS,
    variant_header=VARIANT_HEADER,
):
    _write_csv(directory / "sellers.csv", SELLER_HEADER, sellers)
    _write_csv(directory / "products.csv", PRODUCT_HEADER, products)
    _write_csv(directory / "variants.csv", variant_header, variants)
    return directory


def _variant_with(index, column, value):
    """VARIANTS with one cell of one row replaced."""
    rows = [list(r) for r in VARIANTS]
    rows[index][VARIANT_HEADER.index(column)] = value
    return rows


@pytest.fixture
def conn(test_database_url):
    c = psycopg.connect(test_database_url, **CONNECT_KWARGS)
    try:
        c.execute("TRUNCATE sellers, products, variants")
        yield c
    finally:
        c.close()


def _counts(conn):
    return tuple(
        conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        for table in ("sellers", "products", "variants")
    )


def _assert_empty(conn):
    assert _counts(conn) == (0, 0, 0), "tables were not empty before the import"


def _failure(conn, directory):
    """The exception import_catalog raises, or None."""
    try:
        import_catalog(conn, directory)
    except Exception as e:
        return e
    return None


def _variants(conn):
    return conn.execute(
        "SELECT variant_id, product_id, color, size, price, stock FROM variants ORDER BY 1"
    ).fetchall()


def test_import_loads_every_row(conn, tmp_path):
    _assert_empty(conn)
    _write_catalog(tmp_path)

    counts = import_catalog(conn, tmp_path)

    assert counts == ImportCounts(2, 3, 6)
    assert set(conn.execute("SELECT seller_id, name FROM sellers").fetchall()) == set(SELLER_ROWS)
    assert conn.execute(
        "SELECT product_id, prod_name, category, index_group, detail_desc, seller_id"
        " FROM products ORDER BY 1"
    ).fetchall() == sorted(PRODUCT_ROWS)
    assert _variants(conn) == sorted(VARIANT_ROWS)


def test_leading_zero_ids_stay_text(conn, tmp_path):
    _assert_empty(conn)
    _write_catalog(
        tmp_path,
        sellers=[["007", "Seller Seven"]],
        products=[["00120", "Tee", "T-shirt", "Menswear", "Plain.", "007", ""]],
        variants=[["00120_M", "0012001", "00120", "Black", "M", "999", "1", ""]],
    )

    import_catalog(conn, tmp_path)

    assert conn.execute("SELECT seller_id FROM sellers").fetchall() == [("007",)]
    assert conn.execute("SELECT product_id, seller_id FROM products").fetchall() == [
        ("00120", "007")
    ]
    assert conn.execute("SELECT variant_id, product_id FROM variants").fetchall() == [
        ("00120_M", "00120")
    ]


def test_price_and_stock_are_integers(conn, tmp_path):
    _assert_empty(conn)
    _write_catalog(
        tmp_path,
        sellers=[SELLERS[0]],
        products=[PRODUCTS[0]],
        variants=[["var_0000003_M", "0000003001", "prd_0000003", "Black", "M", "4999", "0", ""]],
    )

    import_catalog(conn, tmp_path)

    price, stock, price_type, stock_type = conn.execute(
        "SELECT price, stock, pg_typeof(price)::text, pg_typeof(stock)::text FROM variants"
    ).fetchone()
    assert price == 4999 and isinstance(price, int)
    assert stock == 0 and isinstance(stock, int)
    assert (price_type, stock_type) == ("integer", "integer")


def test_description_text_is_stored_unchanged(conn, tmp_path):
    _assert_empty(conn)
    text = '  Soft, "double ""quoted""" and café cotton.\nSecond line.  '
    product = list(PRODUCTS[0])
    product[PRODUCT_HEADER.index("detail_desc")] = text
    _write_catalog(tmp_path, sellers=[SELLERS[0]], products=[product], variants=[])

    import_catalog(conn, tmp_path)

    assert conn.execute("SELECT detail_desc FROM products").fetchone() == (text,)


def test_header_missing_column_rejected(conn, tmp_path):
    _assert_empty(conn)
    header = [c for c in VARIANT_HEADER if c != "stock"]
    rows = [[c for c, h in zip(r, VARIANT_HEADER, strict=True) if h != "stock"] for r in VARIANTS]
    _write_catalog(tmp_path, variants=rows, variant_header=header)

    err = _failure(conn, tmp_path)

    assert err is not None, "no error raised"
    assert isinstance(err, CatalogImportError), f"wrong error: {type(err).__name__}"
    assert "variants.csv" in str(err)
    assert _counts(conn) == (0, 0, 0)


def test_header_extra_column_rejected(conn, tmp_path):
    _assert_empty(conn)
    rows = [[*r, "0"] for r in VARIANTS]
    _write_catalog(tmp_path, variants=rows, variant_header=[*VARIANT_HEADER, "discount"])

    err = _failure(conn, tmp_path)

    assert err is not None, "no error raised"
    assert isinstance(err, CatalogImportError), f"wrong error: {type(err).__name__}"
    assert "variants.csv" in str(err)
    assert "discount" in str(err)


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("price", "49.99"),
        ("price", "+4999"),
        ("price", "49_99"),
        ("price", ""),
        ("stock", "3.0"),
    ],
    ids=["price-decimal", "price-plus", "price-underscore", "price-empty", "stock-decimal"],
)
def test_non_integer_cell_rejected(conn, tmp_path, column, value):
    _assert_empty(conn)
    _write_catalog(tmp_path, variants=_variant_with(1, column, value))

    err = _failure(conn, tmp_path)

    assert err is not None, "no error raised"
    assert isinstance(err, CatalogImportError), f"wrong error: {type(err).__name__}"
    for part in ("variants.csv", "line 3", column):
        assert part in str(err), f"{part!r} missing from: {err}"


def _bad_variant_price_zero():
    return {"variants": _variant_with(2, "price", "0")}


def _bad_variant_stock_negative():
    return {"variants": _variant_with(2, "stock", "-1")}


def _bad_product_category():
    rows = [list(r) for r in PRODUCTS]
    rows[0][PRODUCT_HEADER.index("category")] = "Skirt"
    return {"products": rows}


def _bad_product_index_group():
    rows = [list(r) for r in PRODUCTS]
    rows[0][PRODUCT_HEADER.index("index_group")] = "Childrenswear"
    return {"products": rows}


def _bad_variant_unknown_product():
    return {"variants": _variant_with(2, "product_id", "prd_9999999")}


def _bad_product_unknown_seller():
    rows = [list(r) for r in PRODUCTS]
    rows[0][PRODUCT_HEADER.index("seller_id")] = "sel_99"
    return {"products": rows}


def _bad_variant_repeated_id():
    return {"variants": _variant_with(2, "variant_id", VARIANTS[1][0])}


@pytest.mark.parametrize(
    ("make_bad", "constraint"),
    [
        (_bad_variant_price_zero, "variants_price_positive"),
        (_bad_variant_stock_negative, "variants_stock_nonnegative"),
        (_bad_product_category, "products_category_d24"),
        (_bad_product_index_group, "products_index_group_d24"),
        (_bad_variant_unknown_product, "variants_product_fk"),
        (_bad_product_unknown_seller, "products_seller_fk"),
        (_bad_variant_repeated_id, "variants_pkey"),
    ],
    ids=[
        "variants_price_positive",
        "variants_stock_nonnegative",
        "products_category_d24",
        "products_index_group_d24",
        "variants_product_fk",
        "products_seller_fk",
        "variants_pkey",
    ],
)
def test_database_constraint_rejects_row(conn, tmp_path, make_bad, constraint):
    _assert_empty(conn)
    _write_catalog(tmp_path, **make_bad())

    err = _failure(conn, tmp_path)

    assert err is not None, "no error raised"
    assert isinstance(err, psycopg.Error), f"wrong error: {type(err).__name__}"
    assert err.diag.constraint_name == constraint


def test_failed_import_rolls_back_everything(conn, tmp_path):
    _assert_empty(conn)
    variants = [VARIANTS[1], VARIANTS[2], _variant_with(0, "price", "0")[0]]
    _write_catalog(tmp_path, variants=variants)

    err = _failure(conn, tmp_path)

    assert err is not None, "no error raised"
    assert isinstance(err, psycopg.errors.CheckViolation), f"wrong error: {type(err).__name__}"
    assert _counts(conn) == (0, 0, 0), "failed import left rows behind"


def test_import_refuses_nonempty_catalog(conn, tmp_path):
    _assert_empty(conn)
    conn.execute("INSERT INTO sellers (seller_id, name) VALUES ('sel_99', 'Existing')")
    conn.execute(
        "INSERT INTO products (product_id, prod_name, category, index_group, detail_desc,"
        " seller_id) VALUES ('prd_99', 'Existing', 'Dress', 'Menswear', 'Existing.', 'sel_99')"
    )
    conn.execute(
        "INSERT INTO variants (variant_id, product_id, color, size, price, stock)"
        " VALUES ('var_99_M', 'prd_99', 'Black', 'M', 1000, 1)"
    )
    _write_catalog(tmp_path)

    err = _failure(conn, tmp_path)

    assert err is not None, "no error raised"
    assert isinstance(err, CatalogImportError), f"wrong error: {type(err).__name__}"
    for part in ("catalog is not empty", "sellers", "products", "variants"):
        assert part in str(err), f"{part!r} missing from: {err}"
    assert conn.execute("SELECT seller_id FROM sellers").fetchall() == [("sel_99",)]
    assert conn.execute("SELECT product_id FROM products").fetchall() == [("prd_99",)]
    assert conn.execute("SELECT variant_id FROM variants").fetchall() == [("var_99_M",)]


def test_missing_file_names_the_file(conn, tmp_path):
    _assert_empty(conn)
    _write_catalog(tmp_path)
    (tmp_path / "sellers.csv").unlink()

    err = _failure(conn, tmp_path)

    assert err is not None, "no error raised"
    assert isinstance(err, FileNotFoundError), f"wrong error: {type(err).__name__}"
    assert "sellers.csv" in str(err)
    assert _counts(conn) == (0, 0, 0)


def _run_cli(directory, database_url):
    return subprocess.run(
        [sys.executable, "-m", "core.catalog_import", str(directory)],
        env={**os.environ, "DATABASE_URL": database_url},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_cli_loads_and_prints_counts(conn, tmp_path, test_database_url):
    _assert_empty(conn)
    _write_catalog(tmp_path)

    result = _run_cli(tmp_path, test_database_url)

    assert result.returncode == 0, result.stderr
    assert result.stdout == "sellers=2 products=3 variants=6\n"
    assert _counts(conn) == (2, 3, 6)


def test_cli_bad_row_exits_1(conn, tmp_path, test_database_url):
    _assert_empty(conn)
    _write_catalog(tmp_path, variants=_variant_with(2, "price", "0"))

    result = _run_cli(tmp_path, test_database_url)

    assert result.returncode == 1, result.stdout
    assert "import failed:" in result.stderr
    assert "variants_price_positive" in result.stderr
    assert "Traceback" not in result.stderr
    assert _counts(conn) == (0, 0, 0)
