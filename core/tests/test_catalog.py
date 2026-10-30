"""Catalog search, its filters, and the catalog tables' guards (D6, D8, D24, Q1, Q1a).

The pure filter tests need no database. Every other test runs on catalog_conn, which
truncates the catalog tables in the branch test database and loads the fixture below.
Products are inserted out of ID order (P3, P1, P4, P2) and P1's variants S before M, so
heap order differs from the order the search must return.
"""

import secrets

import psycopg
import pytest
from psycopg.errors import CheckViolation, ForeignKeyViolation
from pydantic import ValidationError

from core import catalog, mandates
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


def test_search_route_returns_products_with_variants(catalog_conn, client, fresh_user):
    response = client.get(
        "/catalog/search?q=relaxed&color=Dark%20Blue&size=M", headers=_as(fresh_user())
    )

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
                        "image_url": None,
                    }
                ],
            }
        ]
    }


def test_search_route_rejects_unknown_param(catalog_conn, client, fresh_user):
    user_id = fresh_user()
    ok = client.get("/catalog/search?color=Black", headers=_as(user_id))
    assert ok.status_code == 200
    assert len(ok.json()["products"]) == 1

    assert client.get("/catalog/search?colour=Black", headers=_as(user_id)).status_code == 422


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


def test_search_route_reports_unknown_color(catalog_conn, client, fresh_user):
    user_id = fresh_user()
    ok = client.get("/catalog/search?color=White", headers=_as(user_id))
    assert ok.status_code == 200
    assert len(ok.json()["products"]) == 1

    response = client.get("/catalog/search?color=Navy", headers=_as(user_id))

    assert response.status_code == 422
    assert response.json() == {
        "detail": {
            "reasons": ["unknown_value"],
            "field": "color",
            "allowed": ["Black", "Dark Blue", "White"],
        }
    }


# Catalog lists


UNKNOWN_USER = (401, {"detail": {"reasons": ["unknown_user"]}})


def _as(user_id: str) -> dict:
    return {"X-Demo-User": user_id}


def _answer(r) -> tuple:
    try:
        return (r.status_code, r.json())
    except ValueError:
        return (r.status_code, r.text)


def _unknown_user(conn) -> str:
    """A user ID of fresh_user's shape that is not in `users`."""
    user_id = "usr_t" + secrets.token_hex(8)
    assert conn.execute("SELECT 1 FROM users WHERE user_id = %s", [user_id]).fetchone() is None
    return user_id


def _assert_refuses_unknown_user(api, conn, user_id: str, path: str) -> None:
    assert api.get(path, headers=_as(user_id)).status_code == 200
    unknown = _unknown_user(conn)

    missing = _answer(api.get(path))
    assert missing == UNKNOWN_USER, f"missing X-Demo-User let in: {missing}"
    stranger = _answer(api.get(path, headers=_as(unknown)))
    assert stranger == UNKNOWN_USER, f"unknown X-Demo-User let in: {stranger}"


def _variant_ids(body: dict) -> list[str]:
    return [v["variant_id"] for v in body["variants"]]


def test_sellers_route_lists_every_seller_by_id(catalog_conn, api, fresh_user):
    catalog_conn.execute("INSERT INTO sellers (seller_id, name) VALUES ('sel_00', 'Seller Zero')")
    rows = catalog_conn.execute("SELECT seller_id FROM sellers").fetchall()
    assert sorted(row[0] for row in rows) == ["sel_00", "sel_01", "sel_02"]

    r = api.get("/catalog/sellers", headers=_as(fresh_user()))

    assert r.status_code == 200, _answer(r)
    ids = [s["seller_id"] for s in r.json()["sellers"]]
    assert set(ids) == {"sel_00", "sel_01", "sel_02"}, f"sellers missing: {ids}"
    assert ids == ["sel_00", "sel_01", "sel_02"], f"sellers not in seller_id order: {ids}"
    assert r.json() == {
        "sellers": [
            {"seller_id": "sel_00", "name": "Seller Zero"},
            {"seller_id": "sel_01", "name": "Seller One"},
            {"seller_id": "sel_02", "name": "Seller Two"},
        ]
    }


def test_options_route_lists_categories_in_d24_order(catalog_conn, api, fresh_user):
    r = api.get("/catalog/options", headers=_as(fresh_user()))

    assert r.status_code == 200, _answer(r)
    categories = r.json()["categories"]
    assert categories == ["Trousers", "T-shirt", "Dress"], (
        f"categories not in D24 order: {categories}"
    )


def test_options_route_colors_match_the_color_422(catalog_conn, api, fresh_user):
    catalog_conn.execute(INSERT_VARIANT, ("var_0000004002_M", P4, "Beige", "M", 999, 0))
    stocks = catalog_conn.execute("SELECT stock FROM variants WHERE color = 'Beige'").fetchall()
    assert [row[0] for row in stocks] == [0]
    user_id = fresh_user()

    r = api.get("/catalog/options", headers=_as(user_id))

    assert r.status_code == 200, _answer(r)
    colors = r.json()["colors"]
    assert colors == ["Beige", "Black", "Dark Blue", "White"], f"options colors wrong: {colors}"
    refused = api.get("/catalog/search?color=Navy", headers=_as(user_id))
    assert refused.status_code == 422, _answer(refused)
    allowed = refused.json()["detail"]["allowed"]
    assert colors == allowed, f"options colors differ from the colour 422: {colors} != {allowed}"


def test_options_route_lists_sizes_xs_to_xl(catalog_conn, api, fresh_user):
    r = api.get("/catalog/options", headers=_as(fresh_user()))

    assert r.status_code == 200, _answer(r)
    sizes = r.json()["sizes"]
    assert sizes == ["XS", "S", "M", "L", "XL"], f"sizes not XS to XL: {sizes}"


def test_product_route_returns_only_in_stock_variants(catalog_conn, api, fresh_user):
    out = catalog_conn.execute(
        "SELECT stock FROM variants WHERE variant_id = 'var_0000001001_L' AND product_id = %s",
        [P1],
    ).fetchone()
    assert out == (0,)

    r = api.get(f"/catalog/products/{P1}", headers=_as(fresh_user()))

    assert r.status_code == 200, _answer(r)
    ids = _variant_ids(r.json())
    assert set(ids) == {"var_0000001001_M", "var_0000001002_S"}, (
        f"out-of-stock variant listed: {ids}"
    )
    _, prod_name, category, _, detail_desc, seller_id = next(p for p in PRODUCTS if p[0] == P1)
    body = r.json()
    assert (body["prod_name"], body["category"], body["detail_desc"], body["seller_id"]) == (
        prod_name,
        category,
        detail_desc,
        seller_id,
    )


def test_product_route_orders_variants_by_id(catalog_conn, api, fresh_user):
    inserted = [v[0] for v in VARIANTS]
    assert inserted.index("var_0000001002_S") < inserted.index("var_0000001001_M")

    r = api.get(f"/catalog/products/{P1}", headers=_as(fresh_user()))

    assert r.status_code == 200, _answer(r)
    ids = _variant_ids(r.json())
    assert ids == ["var_0000001001_M", "var_0000001002_S"], (
        f"variants not in variant_id order: {ids}"
    )


def test_product_route_with_none_in_stock_has_no_variants(catalog_conn, api, fresh_user):
    _product(catalog_conn, "prd_0000005", seller="sel_01")
    _variant(catalog_conn, "var_0000005001_M", "prd_0000005", stock=0)
    _variant(catalog_conn, "var_0000005002_M", "prd_0000005", stock=0)
    rows = catalog_conn.execute(
        "SELECT stock FROM variants WHERE product_id = 'prd_0000005'"
    ).fetchall()
    assert [row[0] for row in rows] == [0, 0]

    r = api.get("/catalog/products/prd_0000005", headers=_as(fresh_user()))

    assert r.status_code == 200, _answer(r)
    variants = r.json()["variants"]
    assert variants == [], f"variants listed for a product with none in stock: {variants}"
    assert r.json()["product_id"] == "prd_0000005"


def test_product_route_hides_stock(catalog_conn, api, fresh_user):
    r = api.get(f"/catalog/products/{P1}", headers=_as(fresh_user()))

    assert r.status_code == 200, _answer(r)
    body = r.json()
    assert body["variants"]
    for v in body["variants"]:
        assert set(v) == {"variant_id", "color", "size", "price", "image_url"}
    assert set(body) == {
        "product_id",
        "prod_name",
        "category",
        "detail_desc",
        "seller_id",
        "variants",
    }


def test_product_route_unknown_id_is_404(catalog_conn, api, fresh_user):
    found = catalog_conn.execute("SELECT 1 FROM products WHERE product_id = 'prd_9999999'")
    assert found.fetchone() is None
    user_id = fresh_user()
    assert api.get(f"/catalog/products/{P1}", headers=_as(user_id)).status_code == 200

    r = api.get("/catalog/products/prd_9999999", headers=_as(user_id))

    assert r.status_code == 404, f"unknown product not refused: {_answer(r)}"
    assert r.json() == {"detail": {"reasons": ["not_found"]}}


def test_sellers_route_refuses_unknown_user(catalog_conn, api, fresh_user):
    _assert_refuses_unknown_user(api, catalog_conn, fresh_user(), "/catalog/sellers")


def test_options_route_refuses_unknown_user(catalog_conn, api, fresh_user):
    _assert_refuses_unknown_user(api, catalog_conn, fresh_user(), "/catalog/options")


def test_product_route_refuses_unknown_user(catalog_conn, api, fresh_user):
    _assert_refuses_unknown_user(api, catalog_conn, fresh_user(), f"/catalog/products/{P1}")


# Search caller and the shared colour list


def _slot(*colors: str) -> dict:
    return {"id": "slot1", "hard": {"color": list(colors), "size": None}, "soft": []}


class _NoQueryConn:
    """A connection that fails the test if anything queries it."""

    def execute(self, *args, **kwargs):
        raise AssertionError("mandate check ran its own colour query")


def test_search_route_refuses_missing_user(catalog_conn, api, fresh_user):
    r = api.get("/catalog/search?color=Black", headers=_as(fresh_user()))
    assert r.status_code == 200, _answer(r)

    missing = _answer(api.get("/catalog/search?color=Black"))

    assert missing == UNKNOWN_USER, f"missing X-Demo-User let in: {missing}"


def test_search_route_refuses_unknown_user(catalog_conn, api, fresh_user):
    r = api.get("/catalog/search?color=Black", headers=_as(fresh_user()))
    assert r.status_code == 200, _answer(r)
    unknown = _unknown_user(catalog_conn)

    stranger = _answer(api.get("/catalog/search?color=Black", headers=_as(unknown)))

    assert stranger == UNKNOWN_USER, f"unknown X-Demo-User let in: {stranger}"


def test_search_route_unknown_color_matches_options(catalog_conn, api, fresh_user):
    catalog_conn.execute(INSERT_VARIANT, ("var_0000004002_M", P4, "Beige", "M", 999, 0))
    stocks = catalog_conn.execute("SELECT stock FROM variants WHERE color = 'Beige'").fetchall()
    assert [row[0] for row in stocks] == [0]
    user_id = fresh_user()
    r = api.get("/catalog/options", headers=_as(user_id))
    assert r.status_code == 200, _answer(r)
    colors = r.json()["colors"]
    assert colors == ["Beige", "Black", "Dark Blue", "White"], f"options colors wrong: {colors}"

    refused = _answer(api.get("/catalog/search?color=Navy", headers=_as(user_id)))

    expected = (
        422,
        {"detail": {"reasons": ["unknown_value"], "field": "color", "allowed": colors}},
    )
    assert refused == expected, f"colour 422 is not the unknown_value refusal: {refused}"


def test_out_of_stock_colour_accepted_by_search_and_mandate_check(catalog_conn, api, fresh_user):
    catalog_conn.execute(INSERT_VARIANT, ("var_0000001003_M", P1, "Red", "M", 4999, 0))
    stocks = catalog_conn.execute("SELECT stock FROM variants WHERE color = 'Red'").fetchall()
    assert [row[0] for row in stocks] == [0]
    with pytest.raises(mandates.UnknownValue) as e:
        mandates.check_vocabulary(catalog_conn, [_slot("Navy")])
    assert "Red" in e.value.allowed, f"check not reading this catalog: {e.value.allowed}"

    r = api.get("/catalog/search?color=Red", headers=_as(fresh_user()))

    assert _answer(r) == (200, {"products": []})
    assert mandates.check_vocabulary(catalog_conn, [_slot("Red")]) is None


def test_mandate_check_accepts_colour_added_after_start(catalog_conn):
    colour = f"Test Colour {secrets.token_hex(4)}"
    with pytest.raises(mandates.UnknownValue) as e:
        mandates.check_vocabulary(catalog_conn, [_slot(colour)])
    assert colour not in e.value.allowed

    catalog_conn.execute(INSERT_VARIANT, ("var_0000002002_M", P2, colour, "M", 6000, 1))

    assert mandates.check_vocabulary(catalog_conn, [_slot(colour)]) is None
    with pytest.raises(mandates.UnknownValue) as e:
        mandates.check_vocabulary(catalog_conn, [_slot("Navy")])
    assert e.value.allowed == catalog.catalog_colors(catalog_conn)


def test_mandate_check_reads_catalog_colors(monkeypatch):
    seen = []

    def fake(conn):
        seen.append(conn)
        return ["Sentinel Colour"]

    monkeypatch.setattr(catalog, "catalog_colors", fake)
    stub = _NoQueryConn()

    assert mandates.check_vocabulary(stub, [_slot("Sentinel Colour")]) is None
    with pytest.raises(mandates.UnknownValue) as e:
        mandates.check_vocabulary(stub, [_slot("Black")])
    assert e.value.allowed == ["Sentinel Colour"]
    assert seen == [stub, stub]
