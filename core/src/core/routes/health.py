"""GET /health: whether Core can reach its database.

It runs SELECT 1, so a 200 means a query really ran. A pool timeout or a connection error
becomes 503 within about db.POOL_TIMEOUT_S seconds; the route never hangs.
"""

from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from psycopg_pool import ConnectionPool, PoolTimeout
from pydantic import BaseModel

from core.db import get_pool

router = APIRouter()


class Health(BaseModel):
    status: Literal["ok", "error"]
    database: Literal["reachable", "unreachable"]


@router.get("/health", response_model=Health, responses={503: {"model": Health}})
def health(pool: Annotated[ConnectionPool, Depends(get_pool)]) -> Health | JSONResponse:
    try:
        conn = pool.getconn()
        try:
            with conn.transaction():
                conn.execute("SELECT 1")
        finally:
            pool.putconn(conn)
    except (PoolTimeout, psycopg.OperationalError):
        down = Health(status="error", database="unreachable")
        return JSONResponse(status_code=503, content=down.model_dump())
    return Health(status="ok", database="reachable")
