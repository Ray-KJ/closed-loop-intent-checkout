"""Catalog search, its filters, and the catalog tables' guards (D6, D8, D24, Q1, Q1a).

The pure filter tests need no database. Every other test runs on catalog_conn, which
truncates the catalog tables in the branch test database and loads the fixture below.
Products are inserted out of ID order (P3, P1, P4, P2) and P1's variants S before M, so
heap order differs from the order the search must return.
"""

import psycopg
import pytest
from psycopg.errors import CheckViolation, ForeignKeyViolation
from pydantic import ValidationError

from core.catalog import SearchFilters, UnknownFilterValueError, search_catalog
from core.db import CONNECT_KWARGS

P1, P2, P3, P4 = "prd_0000001", "prd_0000002", "prd_0000003", "prd_0000004"

SELLERS = [("sel_01", "Seller One"), ("sel_02", "Seller Two")]

# (product_id, prod_name, category, index_group, detail_desc, seller_id), in insert order.
PRODUCTS = [
    (P3, "Jersey Dress", "Dress", "Ladieswear", "Short dress in cotton jersey.", "sel_01"),
    (
        P1,
        "Relaxed Joggers",
        "Trousers",
        "Divided",
        "Relaxed fit joggers in soft cotton jersey.",
        "sel_01",
    ),
    (
        P4,
        "Cotton Tee",
        "T-shirt",
        "Menswear",
        "T-shirt in soft cotton jersey. 100% cotton.",
        "sel_02",
    ),
    (P2, "Slim Joggers", "Trousers", "Menswear", "Slim fit joggers in cotton blend.", "sel_02"),
]

# (variant_id, product_id, color, size, price, stock), in insert order.
VARIANTS = [
    ("var_0000001002_S", P1, "Black", "S", 4999, 3),
    ("var_0000001001_M", P1, "Dark Blue", "M", 4999, 5),
    ("var_0000001001_L", P1, "Dark Blue", "L", 4999, 0),
    ("var_0000002001_M", P2, "Dark Blue", "M", 6001, 4),
    ("var_0000002001_S", P2, "Dark Blue", "S", 6000, 2),
    ("var_0000003001_M", P3, "Dark Blue", "M", 3999, 1),
    ("var_0000004001_M", P4, "White", "M", 999, 10),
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
def catalog_conn(test_database_url):
    conn = psycopg.connect(test_database_url, **CONNECT_KWARGS)
    try:
        conn.execute("TRUNCATE sellers, products, variants")
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO sellers (seller_id, name) VALUES (%s, %s)", SELLERS)
            cur.executemany(INSERT_PRODUCT, PRODUCTS)
            cur.executemany(INSERT_VARIANT, VARIANTS)
        yield conn
    finally:
        conn.close()


def _search(conn, **filters):
    return search_catalog(conn, SearchFilters(**filters))


def _ids(products):
    return [p.product_id for p in products]


def _variants(products):
    """product_id -> its exact variant_id list."""
    return {p.product_id: [v.variant_id for v in p.variants] for p in products}


def _product(conn, product_id, category="Trousers", index_group="Menswear", seller="sel_01"):
    conn.execute(
        INSERT_PRODUCT, (product_id, "Test", category, index_group, "Test product.", seller)
    )


def _variant(conn, variant_id, product_id, price=1000, stock=1):
    conn.execute(INSERT_VARIANT, (variant_id, product_id, "Black", "M", price, stock))


# Pure (no database)


def test_filters_reject_unknown_key():
    assert SearchFilters.model_validate({"q": "jogger"}).q == "jogger"

    with pytest.raises(ValidationError):
        SearchFilters.model_validate({"q": "jogger", "seller": "sel_01"})


def test_filters_reject_negative_max_price():
    assert SearchFilters(max_price=0).max_price == 0

    with pytest.raises(ValidationError):
        SearchFilters(max_price=-1)


def test_filters_treat_blank_strings_as_absent():
    assert SearchFilters(category="Trousers").category == "Trousers"
    assert SearchFilters(category=" Dress ").category == "Dress"

    f = SearchFilters(q="  ", category="", color="", size="")
    assert (f.q, f.category, f.color, f.size) == (None, None, None, None)


# Search


def test_search_without_filters_orders_by_id(catalog_conn):
    assert catalog_conn.execute("SELECT count(*) FROM products").fetchone()[0] == 4
    assert catalog_conn.execute("SELECT count(*) FROM variants").fetchone()[0] == 7

    result = _search(catalog_conn)

    assert _ids(result) == [P1, P2, P3, P4]
    assert _variants(result)[P1] == ["var_0000001001_M", "var_0000001002_S"]


def test_search_filters_by_category(catalog_conn):
    assert {P3, P4} <= set(_ids(_search(catalog_conn)))

    assert _ids(_search(catalog_conn, category="Trousers")) == [P1, P2]


def test_search_filters_by_color(catalog_conn):
    assert {P2, P3, P4} <= set(_ids(_search(catalog_conn)))

    result = _search(catalog_conn, color="Black")

    assert _ids(result) == [P1]
    assert _variants(result)[P1] == ["var_0000001002_S"]


def test_search_filters_by_size(catalog_conn):
    assert P3 in _ids(_search(catalog_conn))

    result = _search(catalog_conn, size="S")

    assert _ids(result) == [P1, P2]
    assert _variants(result) == {P1: ["var_0000001002_S"], P2: ["var_0000002001_S"]}


def test_search_max_price_includes_the_limit(catalog_conn):
    assert _variants(_search(catalog_conn))[P2] == ["var_0000002001_M", "var_0000002001_S"]

    result = _search(catalog_conn, max_price=6000)

    assert _ids(result) == [P1, P2, P3, P4]
    assert _variants(result)[P2] == ["var_0000002001_S"]


def test_search_skips_out_of_stock_variants(catalog_conn):
    row = catalog_conn.execute(
        "SELECT stock FROM variants WHERE variant_id = 'var_0000001001_L'"
    ).fetchone()
    assert row == (0,)

    assert _search(catalog_conn, size="L") == []


def test_search_matches_filters_on_one_variant(catalog_conn):
    assert P1 in _ids(_search(catalog_conn, color="Black"))
    assert P1 in _ids(_search(catalog_conn, size="M"))

    # P1 has Black only in S, and M only in Dark Blue.
    assert _search(catalog_conn, color="Black", size="M") == []


def test_search_q_matches_stemmed_words(catalog_conn):
    assert len(_search(catalog_conn)) == 4

    assert _ids(_search(catalog_conn, q="jogger")) == [P1, P2]
    assert _ids(_search(catalog_conn, q="tee")) == [P4]


def test_search_q_ranks_by_relevance(catalog_conn):
    # P4 has "cotton" three times; the others once each and fall back to ID order.
    assert _ids(_search(catalog_conn, q="cotton")) == [P4, P1, P2, P3]


def test_search_caps_products_not_rows(catalog_conn):
    extra = [f"prd_0000{n}" for n in range(101, 122)]
    # Inserted in reverse ID order, so scan order disagrees with ID order; the cap keeps
    # products by their ranked position (pos <= limit), not by the order rows arrive
    # (rule: cap, D10).
    for product_id in reversed(extra):
        _product(catalog_conn, product_id)
        n = product_id[-3:]
        _variant(catalog_conn, f"var_0000{n}001_M", product_id)
        _variant(catalog_conn, f"var_0000{n}001_S", product_id)
    count = catalog_conn.execute(
        "SELECT count(*) FROM products WHERE category = 'Trousers'"
    ).fetchone()[0]
    assert count == 23

    result = _search(catalog_conn, category="Trousers")

    assert len(result) == 20
    assert _ids(result) == [P1, P2, *extra[:18]]
    for p in result[2:]:
        n = p.product_id[-3:]
        assert _variants([p])[p.product_id] == [f"var_0000{n}001_M", f"var_0000{n}001_S"]


# Route


def test_search_route_returns_products_with_variants(catalog_conn, client):
    response = client.get("/catalog/search?q=relaxed&color=Dark%20Blue&size=M")

    assert response.status_code == 200
    assert response.json() == {
        "products": [
            {
                "product_id": "prd_0000001",
                "prod_name": "Relaxed Joggers",
                "category": "Trousers",
                "detail_desc": "Relaxed fit joggers in soft cotton jersey.",
                "seller_id": "sel_01",
                "variants": [
                    {
                        "variant_id": "var_0000001001_M",
                        "color": "Dark Blue",
                        "size": "M",
                        "price": 4999,
                    }
                ],
            }
        ]
    }


def test_search_route_rejects_unknown_param(catalog_conn, client):
    ok = client.get("/catalog/search?color=Black")
    assert ok.status_code == 200
    assert len(ok.json()["products"]) == 1

    assert client.get("/catalog/search?colour=Black").status_code == 422


# Schema


def test_variant_price_must_be_positive(catalog_conn):
    _product(catalog_conn, "prd_0000900")
    _variant(catalog_conn, "var_0000900001_M", "prd_0000900", price=1)

    with pytest.raises(CheckViolation):
        _variant(catalog_conn, "var_0000900001_S", "prd_0000900", price=0)


def test_variant_stock_cannot_be_negative(catalog_conn):
    _product(catalog_conn, "prd_0000900")
    _variant(catalog_conn, "var_0000900001_M", "prd_0000900", stock=0)

    with pytest.raises(CheckViolation):
        _variant(catalog_conn, "var_0000900001_S", "prd_0000900", stock=-1)


def test_product_category_is_d24_only(catalog_conn):
    _product(catalog_conn, "prd_0000901", category="Dress")

    with pytest.raises(CheckViolation):
        _product(catalog_conn, "prd_0000902", category="Shorts")


def test_product_index_group_is_d24_only(catalog_conn):
    _product(catalog_conn, "prd_0000901", index_group="Divided")

    with pytest.raises(CheckViolation):
        _product(catalog_conn, "prd_0000902", index_group="Baby/Children")


def test_variant_needs_existing_product(catalog_conn):
    _variant(catalog_conn, "var_0000001009_M", "prd_0000001")

    with pytest.raises(ForeignKeyViolation):
        _variant(catalog_conn, "var_9999999001_M", "prd_9999999")


def test_product_needs_existing_seller(catalog_conn):
    _product(catalog_conn, "prd_0000901", seller="sel_01")

    with pytest.raises(ForeignKeyViolation):
        _product(catalog_conn, "prd_0000902", seller="sel_99")


# Vocabulary (Q1a)


def test_filters_reject_unknown_category():
    assert SearchFilters(category="Dress").category == "Dress"

    for bad in ("Shorts", "dress"):
        with pytest.raises(ValidationError) as e:
            SearchFilters(category=bad)
        assert "Trousers" in str(e.value)


def test_search_rejects_unknown_color(catalog_conn):
    assert _ids(_search(catalog_conn, color="Dark Blue")) == [P1, P2, P3]

    for bad in ("Navy", "dark blue"):
        with pytest.raises(UnknownFilterValueError) as e:
            _search(catalog_conn, color=bad)
        assert e.value.field == "color"
        assert e.value.allowed == ["Black", "Dark Blue", "White"]


def test_color_vocab_includes_out_of_stock_colours(catalog_conn):
    catalog_conn.execute(INSERT_VARIANT, ("var_0000001003_M", P1, "Red", "M", 4999, 0))
    rows = catalog_conn.execute("SELECT stock FROM variants WHERE color = 'Red'").fetchall()
    assert rows == [(0,)]

    # A colour that exists only out of stock is known: an empty result, not an error.
    assert _search(catalog_conn, color="Red") == []
    with pytest.raises(UnknownFilterValueError) as e:
        _search(catalog_conn, color="Navy")
    assert e.value.allowed == ["Black", "Dark Blue", "Red", "White"]


def test_search_empty_catalog_rejects_color(catalog_conn):
    assert _ids(_search(catalog_conn, color="Black")) == [P1]

    # A missing catalog fails loudly instead of looking like "no matches" (Q5).
    catalog_conn.execute("TRUNCATE variants")
    assert catalog_conn.execute("SELECT count(*) FROM variants").fetchone()[0] == 0
    with pytest.raises(UnknownFilterValueError) as e:
        _search(catalog_conn, color="Black")
    assert e.value.field == "color"
    assert e.value.allowed == []


def test_search_route_reports_unknown_color(catalog_conn, client):
    ok = client.get("/catalog/search?color=White")
    assert ok.status_code == 200
    assert len(ok.json()["products"]) == 1

    response = client.get("/catalog/search?color=Navy")

    assert response.status_code == 422
    assert response.json() == {
        "detail": {"field": "color", "allowed": ["Black", "Dark Blue", "White"]}
    }
