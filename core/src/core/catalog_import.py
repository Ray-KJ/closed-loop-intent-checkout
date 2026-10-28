"""Load SY's prepared catalog CSVs into sellers, products and variants (D8, D24).

`python -m core.catalog_import <catalog_dir>` reads sellers.csv, products.csv and
variants.csv and writes the three tables in one transaction, so a bad row leaves the
database as it was. The importer validates only what the database cannot see: the header
shape and whether a price or stock cell is a plain integer. Core's own constraints (price
above zero, stock not negative, the D24 lists, both foreign keys) refuse the rest and
their errors propagate unchanged. Every cell is stored as the text the file has; IDs keep
their leading zeros. article_id and image_path are read and dropped: the tables have no
column for them.

A database that already holds catalog rows is refused, never cleared: a re-run would reset
the price and stock that the demo price route and checkout write. To import again, reset
the database.
"""

import csv
import re
import sys
from pathlib import Path
from typing import NamedTuple

import psycopg
from psycopg import Connection, sql

from core import settings
from core.db import CONNECT_KWARGS

CATALOG_TABLES = ("sellers", "products", "variants")

SELLER_COLUMNS = {"seller_id", "name"}
PRODUCT_COLUMNS = {
    "product_id",
    "prod_name",
    "category",
    "index_group",
    "detail_desc",
    "seller_id",
    "image_path",
}
VARIANT_COLUMNS = {
    "variant_id",
    "article_id",
    "product_id",
    "color",
    "size",
    "price",
    "stock",
    "image_path",
}

INTEGER_CELL = re.compile(r"-?[0-9]+", re.ASCII)

INSERT_SELLER = "INSERT INTO sellers (seller_id, name) VALUES (%s, %s)"
INSERT_PRODUCT = (
    "INSERT INTO products (product_id, prod_name, category, index_group, detail_desc, seller_id)"
    " VALUES (%s, %s, %s, %s, %s, %s)"
)
INSERT_VARIANT = (
    "INSERT INTO variants (variant_id, product_id, color, size, price, stock)"
    " VALUES (%s, %s, %s, %s, %s, %s)"
)


class CatalogImportError(ValueError):
    """A header or a cell the importer rejects, or a catalog that is already loaded."""


class ImportCounts(NamedTuple):
    sellers: int
    products: int
    variants: int


def _require_header(path: Path, fieldnames: list[str] | None, expected: set[str]) -> None:
    found = set(fieldnames or [])
    if found != expected:
        raise CatalogImportError(
            f"{path.name}: wrong header columns; "
            f"missing: {sorted(expected - found)}; extra: {sorted(found - expected)}"
        )


def _require_integer(
    path: Path, line: int, row: dict[str, str | None], columns: tuple[str, ...]
) -> None:
    for column in columns:
        cell = row[column]
        if cell is None or not INTEGER_CELL.fullmatch(cell):
            raise CatalogImportError(
                f"{path.name} line {line}, column {column}: {cell!r} is not a plain integer"
            )


def _require_empty(conn: Connection) -> None:
    full = [
        table
        for table in CATALOG_TABLES
        if conn.execute(
            sql.SQL("SELECT EXISTS (SELECT 1 FROM {})").format(sql.Identifier(table))
        ).fetchone()[0]
    ]
    if full:
        raise CatalogImportError(
            f"catalog is not empty: {', '.join(full)} hold rows; reset the database to import again"
        )


def _read_csv(
    catalog_dir: Path,
    name: str,
    columns: set[str],
    integer_columns: tuple[str, ...] = (),
) -> list[dict[str, str]]:
    path = catalog_dir / name
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        _require_header(path, reader.fieldnames, columns)  # rule: header_exact
        rows = []
        for row in reader:
            _require_integer(path, reader.line_num, row, integer_columns)  # rule: integer_cells
            rows.append(row)
    return rows


def import_catalog(conn: Connection, catalog_dir: Path) -> ImportCounts:
    """Write the three CSVs in `catalog_dir` to the catalog tables, all or nothing.

    `conn` is an autocommit connection. Sellers, then products, then variants, so each
    foreign key finds its parent.
    """
    with conn.transaction():  # rule: atomic
        _require_empty(conn)  # rule: refuse_nonempty
        sellers = _read_csv(catalog_dir, "sellers.csv", SELLER_COLUMNS)
        products = _read_csv(catalog_dir, "products.csv", PRODUCT_COLUMNS)
        variants = _read_csv(
            catalog_dir, "variants.csv", VARIANT_COLUMNS, integer_columns=("price", "stock")
        )
        with conn.cursor() as cur:
            cur.executemany(INSERT_SELLER, [(r["seller_id"], r["name"]) for r in sellers])
            cur.executemany(
                INSERT_PRODUCT,
                [
                    (
                        r["product_id"],
                        r["prod_name"],
                        r["category"],
                        r["index_group"],
                        r["detail_desc"],
                        r["seller_id"],
                    )
                    for r in products
                ],
            )
            cur.executemany(
                INSERT_VARIANT,
                [
                    (
                        r["variant_id"],
                        r["product_id"],
                        r["color"],
                        r["size"],
                        int(r["price"]),
                        int(r["stock"]),
                    )
                    for r in variants
                ],
            )
    return ImportCounts(len(sellers), len(products), len(variants))


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python -m core.catalog_import <catalog_dir>", file=sys.stderr)
        return 2
    try:
        with psycopg.connect(settings.database_url(), **CONNECT_KWARGS) as conn:
            counts = import_catalog(conn, Path(argv[0]))
    except (CatalogImportError, OSError, psycopg.Error) as e:
        first_line = (str(e).splitlines() or [""])[0]
        print(f"import failed: {type(e).__name__}: {first_line}", file=sys.stderr)
        return 1
    print(f"sellers={counts.sellers} products={counts.products} variants={counts.variants}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
