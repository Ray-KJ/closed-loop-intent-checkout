"""The catalog routes: thin wrappers over core.catalog.

GET /catalog/search: unknown or invalid query parameters get FastAPI's default 422. A colour
outside the catalog gets the 422 `unknown_value` refusal, {"detail": {"reasons":
["unknown_value"], "field", "allowed"}}, so a caller can correct it. Database errors are not
caught (a 500).
GET /catalog/sellers: every seller, by seller_id.
GET /catalog/options: the categories, colours and sizes the checks accept.
GET /catalog/products/{product_id}: one product with its in-stock variants; 404 `not_found`.
Search and products give each variant an `image_url`, null when Core has no photo (C40).
Search, sellers, options and products refuse a missing or unknown X-Demo-User with 401
`unknown_user`.
GET /catalog/images/{name}: a product photo, `image/jpeg`. It is open: a browser `<img>`
cannot send X-Demo-User. 404 `not_found` for any name but 10 digits plus `.jpg`, or no file.

Lines marked `# rule:` are each guarded by a deletion test.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from psycopg import Connection
from pydantic import BaseModel

from core import images
from core.catalog import (
    CatalogOptions,
    Product,
    ProductNotFound,
    SearchFilters,
    SellerList,
    UnknownFilterValueError,
    Variant,
    catalog_options,
    get_product,
    list_sellers,
    search_catalog,
)
from core.db import get_conn
from core.users import caller, refusal

router = APIRouter()

Conn = Annotated[Connection, Depends(get_conn)]


class VariantView(Variant):
    image_url: str | None


class ProductView(Product):
    variants: list[VariantView]


class SearchView(BaseModel):
    products: list[ProductView]


def _with_images(product: Product) -> ProductView:
    """The product as the routes show it: each variant with its photo URL."""
    variants = [
        VariantView(**variant.model_dump(), image_url=images.image_url(variant.variant_id))
        for variant in product.variants
    ]
    return ProductView(**product.model_dump(exclude={"variants"}), variants=variants)


@router.get(
    "/catalog/search",
    response_model=SearchView,
    dependencies=[Depends(caller)],  # rule: search_caller
)
def search(filters: Annotated[SearchFilters, Query()], conn: Conn) -> SearchView:
    try:
        return SearchView(products=[_with_images(p) for p in search_catalog(conn, filters)])
    except UnknownFilterValueError as e:
        raise refusal(422, "unknown_value", field=e.field, allowed=e.allowed) from e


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
    response_model=ProductView,
    dependencies=[Depends(caller)],  # rule: product_caller
)
def product(product_id: str, conn: Conn) -> ProductView:
    try:
        return _with_images(get_product(conn, product_id))
    except ProductNotFound as e:
        raise refusal(404, "not_found") from e


@router.get("/catalog/images/{name}")
def image(name: str) -> FileResponse:
    path = images.photo_path(name)
    if path is None:
        raise refusal(404, "not_found")
    return FileResponse(path, media_type="image/jpeg")
