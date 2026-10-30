"""Catalog search: the one search the agent loop and the frontend both use (D6, D8, D24).

The orchestrator calls search_catalog directly for each `search` proposal (the agent never
calls Core); GET /catalog/search is a thin wrapper. Filters are exact, case-sensitive
catalog values, the same fields the rule engine checks (D17), and a colour or category
outside the catalog vocabulary is an error naming the allowed values, not an empty result
(Q1a). Every value reaches SQL as a bound parameter; all SQL text below is fixed.

The catalog read routes use the rest: list_sellers, catalog_options (the values the checks
accept, read from the same objects the checks use, D38) and get_product (one product with
its in-stock variants; stock is never exposed).

search_catalog's `exclude` leaves the given products out before the ranking and the cap, so
a caller that leaves some out still gets up to SEARCH_LIMIT others; the orchestrator passes
the products a mandate's earlier runs failed (C23). GET /catalog/search passes nothing.

search_catalog's `sellers` keeps only those sellers' products, also before the ranking and
the cap; `None` means any seller. The orchestrator passes the mandate's `seller_allowlist`
(C37); GET /catalog/search passes nothing.

Lines marked `# rule:` are each guarded by a deletion test; each is one list entry or one
statement, so deleting it alone leaves code that runs.
"""

from collections.abc import Sequence
from typing import Literal, get_args

import psycopg
from psycopg import sql
from pydantic import BaseModel, ConfigDict, NonNegativeInt, field_validator

SEARCH_LIMIT = 20

# D24 (applied from C6). Migration 0002 repeats this list as literals.
Category = Literal["Trousers", "T-shirt", "Dress"]

# One size set for every category (D29), in size order; mandates builds its checks from it.
SIZES = ("XS", "S", "M", "L", "XL")


class UnknownFilterValueError(ValueError):
    """A filter value outside the catalog vocabulary; `allowed` lists the values that exist."""

    def __init__(self, field: str, allowed: list[str]):
        self.field = field
        self.allowed = sorted(allowed)
        super().__init__(f"unknown {field}; allowed: {', '.join(self.allowed)}")


class SearchFilters(BaseModel):
    """Exactly the keys of a `search` proposal (contracts §5); any other key is rejected."""

    model_config = ConfigDict(extra="forbid")  # rule: extra_forbid

    q: str | None = None
    category: Category | None = None  # rule: category_vocab
    color: str | None = None
    size: str | None = None
    max_price: NonNegativeInt | None = None  # rule: max_price_ge0

    @field_validator("q", "category", "color", "size", mode="before")  # rule: blank_is_none
    @classmethod
    def _blank_is_none(cls, v: object) -> object:
        if isinstance(v, str):
            return v.strip() or None
        return v


class Variant(BaseModel):
    variant_id: str
    color: str
    size: str
    price: int


class Product(BaseModel):
    product_id: str
    prod_name: str
    category: str
    detail_desc: str
    seller_id: str
    variants: list[Variant]


class SearchResult(BaseModel):
    products: list[Product]


class Seller(BaseModel):
    seller_id: str
    name: str


class SellerList(BaseModel):
    sellers: list[Seller]


class CatalogOptions(BaseModel):
    categories: list[str]
    colors: list[str]
    sizes: list[str]


class ProductNotFound(LookupError):
    """No product has this product_id."""

    def __init__(self, product_id: str):
        self.product_id = product_id
        super().__init__(f"unknown product {product_id}")


def catalog_colors(conn: psycopg.Connection) -> list[str]:
    """Every colour any variant has, in stock or not, each once, in code-point order."""
    rows = conn.execute("SELECT color FROM variants").fetchall()  # rule: color_any_stock
    colors = list(dict.fromkeys(row[0] for row in rows))
    colors.sort()  # rule: colors_sorted
    return colors


def check_color(conn: psycopg.Connection, color: str | None) -> None:
    """Raise UnknownFilterValueError unless color is a colour some variant has, in stock or not."""
    if color is None:
        return
    known = catalog_colors(conn)
    if color not in known:
        raise UnknownFilterValueError("color", known)


def _search_query(
    filters: SearchFilters, exclude: Sequence[str] = (), sellers: Sequence[str] | None = None
) -> tuple[sql.Composed, dict]:
    """One statement: matching variants, then their products ranked, then joined and capped."""
    params = {
        "q": filters.q,
        "category": filters.category,
        "color": filters.color,
        "size": filters.size,
        "max_price": filters.max_price,
        "limit": SEARCH_LIMIT,
        "excluded": list(exclude),
        "sellers": list(sellers) if sellers is not None else None,
    }
    has_q = filters.q is not None
    conditions = [  # (SQL, applies); every one must hold on the same variant row
        ("v.stock > 0", True),  # rule: in_stock
        ("p.category = %(category)s", filters.category is not None),  # rule: category
        ("v.color = %(color)s", filters.color is not None),  # rule: color
        ("v.size = %(size)s", filters.size is not None),  # rule: size
        ("v.price <= %(max_price)s", filters.max_price is not None),  # rule: max_price
        ("p.search @@ plainto_tsquery('english', %(q)s)", has_q),  # rule: q
        ("p.product_id <> ALL(%(excluded)s)", bool(exclude)),  # rule: leave_out_failed
        ("p.seller_id = ANY(%(sellers)s)", sellers is not None),  # rule: seller_allowlist
    ]
    product_order = [
        ("ts_rank(p.search, plainto_tsquery('english', %(q)s)) DESC", has_q),  # rule: rank
        ("p.product_id", True),  # rule: id_order
    ]
    kept = [  # the cap reads the ranked position, so plan order can't pick the 20
        "picked.pos <= %(limit)s",  # rule: cap
    ]
    row_order = [
        "picked.pos",
        "m.variant_id",  # rule: variant_order
    ]

    where = [sql.SQL(text) for text, applies in conditions if applies]
    order = [sql.SQL(text) for text, applies in product_order if applies]
    over = sql.SQL("ORDER BY {}").format(sql.SQL(", ").join(order)) if order else sql.SQL("")
    query = sql.SQL(
        """
        WITH matching AS (
            SELECT v.variant_id, v.product_id, v.color, v.size, v.price
            FROM variants v JOIN products p ON p.product_id = v.product_id
            WHERE {where}
        ), picked AS (
            SELECT p.product_id, p.prod_name, p.category, p.detail_desc, p.seller_id,
                   row_number() OVER ({over}) AS pos
            FROM products p
            WHERE p.product_id IN (SELECT product_id FROM matching)
        )
        SELECT picked.product_id, picked.prod_name, picked.category, picked.detail_desc,
               picked.seller_id, m.variant_id, m.color, m.size, m.price
        FROM picked JOIN matching m ON m.product_id = picked.product_id
        WHERE {kept}
        ORDER BY {row_order}
        """
    ).format(
        where=sql.SQL(" AND ").join(where) if where else sql.SQL("TRUE"),
        over=over,
        kept=sql.SQL(" AND ").join(sql.SQL(t) for t in kept) if kept else sql.SQL("TRUE"),
        row_order=sql.SQL(", ").join(sql.SQL(t) for t in row_order),
    )
    return query, params


def search_catalog(
    conn: psycopg.Connection,
    filters: SearchFilters,
    *,
    exclude: Sequence[str] = (),
    sellers: Sequence[str] | None = None,
) -> list[Product]:
    """Products with at least one in-stock variant matching every filter, each carrying only
    its matching variants; at most SEARCH_LIMIT products. A product in `exclude` is left out
    before the cap. With `sellers`, only those sellers' products, also before the cap (`[]`
    matches none); `None` is any seller. Raises UnknownFilterValueError for a colour no
    variant has. Database errors propagate."""
    query, params = _search_query(filters, exclude, sellers)
    with conn.transaction():
        check_color(conn, filters.color)  # rule: color_vocab
        rows = conn.execute(query, params).fetchall()

    products: dict[str, Product] = {}
    for product_id, prod_name, category, detail_desc, seller_id, *variant in rows:
        if product_id not in products:
            products[product_id] = Product(
                product_id=product_id,
                prod_name=prod_name,
                category=category,
                detail_desc=detail_desc,
                seller_id=seller_id,
                variants=[],
            )
        variant_id, color, size, price = variant
        products[product_id].variants.append(
            Variant(variant_id=variant_id, color=color, size=size, price=price)
        )
    return list(products.values())


def catalog_options(conn: psycopg.Connection) -> CatalogOptions:
    """The values the checks accept: D24's categories, the catalog's colours, D29's sizes."""
    return CatalogOptions(
        categories=list(get_args(Category)),
        colors=catalog_colors(conn),
        sizes=list(SIZES),
    )


_SELLERS = sql.SQL("SELECT seller_id, name FROM sellers")
_SELLERS += sql.SQL(" ORDER BY seller_id")  # rule: sellers_order


def list_sellers(conn: psycopg.Connection) -> list[Seller]:
    """Every seller, by seller_id. Database errors propagate."""
    rows = conn.execute(_SELLERS).fetchall()
    return [Seller(seller_id=seller_id, name=name) for seller_id, name in rows]


_PRODUCT = sql.SQL("SELECT product_id, prod_name, category, detail_desc, seller_id FROM products")
_PRODUCT += sql.SQL(" WHERE product_id = %(product_id)s")  # rule: product_by_id
_PRODUCT_VARIANTS = sql.SQL(
    "SELECT variant_id, color, size, price FROM variants WHERE product_id = %(product_id)s"
)
_PRODUCT_VARIANTS += sql.SQL(" AND stock > 0")  # rule: product_in_stock
_PRODUCT_VARIANTS += sql.SQL(" ORDER BY variant_id")  # rule: product_variant_order


def get_product(conn: psycopg.Connection, product_id: str) -> Product:
    """The product with its in-stock variants by variant_id (`[]` if none is in stock).
    Raises ProductNotFound for an unknown product_id. Database errors propagate."""
    params = {"product_id": product_id}
    with conn.transaction():
        row = conn.execute(_PRODUCT, params).fetchone()
        if row is None:  # rule: product_missing
            raise ProductNotFound(product_id)
        variants = conn.execute(_PRODUCT_VARIANTS, params).fetchall()
    product_id, prod_name, category, detail_desc, seller_id = row
    return Product(
        product_id=product_id,
        prod_name=prod_name,
        category=category,
        detail_desc=detail_desc,
        seller_id=seller_id,
        variants=[
            Variant(variant_id=variant_id, color=color, size=size, price=price)
            for variant_id, color, size, price in variants
        ],
    )
