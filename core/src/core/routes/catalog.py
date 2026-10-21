"""The catalog routes: thin wrappers over core.catalog.

GET /catalog/search: unknown or invalid query parameters get FastAPI's default 422. A colour
outside the catalog gets 422 with {"detail": {"field", "allowed"}}, so a caller can correct
it. Database errors are not caught (a 500).
GET /catalog/sellers: every seller, by seller_id.
GET /catalog/options: the categories, colours and sizes the checks accept.
GET /catalog/products/{product_id}: one product with its in-stock variants; 404 `not_found`.
The last three refuse a missing or unknown X-Demo-User with 401 `unknown_user`.

Lines marked `# rule:` are each guarded by a deletion test.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from psycopg import Connection

from core.catalog import (
    CatalogOptions,
    Product,
    ProductNotFound,
    SearchFilters,
    SearchResult,
    SellerList,
    UnknownFilterValueError,
    catalog_options,
    get_product,
    list_sellers,
    search_catalog,
)
from core.db import get_conn
from core.users import caller, refusal

router = APIRouter()

Conn = Annotated[Connection, Depends(get_conn)]


@router.get("/catalog/search", response_model=SearchResult)
def search(
    filters: Annotated[SearchFilters, Query()],
    conn: Annotated[Connection, Depends(get_conn)],
) -> SearchResult | JSONResponse:
    try:
        return SearchResult(products=search_catalog(conn, filters))
    except UnknownFilterValueError as e:
        return JSONResponse(
            status_code=422, content={"detail": {"field": e.field, "allowed": e.allowed}}
        )


@router.get(
    "/catalog/sellers",
    response_model=SellerList,
    dependencies=[Depends(caller)],  # rule: sellers_caller
)
def sellers(conn: Conn) -> SellerList:
    return SellerList(sellers=list_sellers(conn))


@router.get(
    "/catalog/options",
    response_model=CatalogOptions,
    dependencies=[Depends(caller)],  # rule: options_caller
)
def options(conn: Conn) -> CatalogOptions:
    return catalog_options(conn)


@router.get(
    "/catalog/products/{product_id}",
    response_model=Product,
    dependencies=[Depends(caller)],  # rule: product_caller
)
def product(product_id: str, conn: Conn) -> Product:
    try:
        return get_product(conn, product_id)
    except ProductNotFound as e:
        raise refusal(404, "not_found") from e
