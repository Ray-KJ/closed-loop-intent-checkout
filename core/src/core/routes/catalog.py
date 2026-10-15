"""GET /catalog/search: a thin wrapper over catalog.search_catalog.

Unknown or invalid query parameters get FastAPI's default 422. A colour outside the
catalog gets 422 with {"detail": {"field", "allowed"}}, so a caller can correct it.
Database errors are not caught (a 500).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from psycopg import Connection

from core.catalog import SearchFilters, SearchResult, UnknownFilterValueError, search_catalog
from core.db import get_conn

router = APIRouter()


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
