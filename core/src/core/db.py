"""The connection pool, and how routes get a connection from it (D4, D8, D13).

One pool per app, opened in the app's lifespan. Both waits are set here and never left to
library defaults: connect_timeout bounds one connection attempt, and the pool's timeout
bounds how long getconn waits for a free connection. A down database therefore costs a
caller about CONNECT_TIMEOUT_S seconds, not a hang.

Transactions belong to the caller (D13). get_conn hands out a connection with autocommit
off and returns it with putconn, which rolls back anything left open. It does not use
pool.connection(), which commits on a clean exit: a route that forgets to finish its
transaction must lose its writes, not save them. Routes write
`with conn.transaction(): ...` themselves.

Nothing here assumes a request: the background worker (D15) can call make_pool and
getconn directly.
"""

from collections.abc import Iterator

from fastapi import Request
from psycopg import Connection
from psycopg_pool import ConnectionPool

CONNECT_TIMEOUT_S = 3
POOL_TIMEOUT_S = 3


def make_pool(conninfo: str, min_size: int = 4) -> ConnectionPool:
    """A closed pool; the caller opens it with pool.open(wait=False).

    Opening without waiting lets the app start while the database is down. check discards
    connections that died during a database restart before handing them out.
    """
    return ConnectionPool(
        conninfo,
        min_size=min_size,
        open=False,
        timeout=POOL_TIMEOUT_S,
        kwargs={"connect_timeout": CONNECT_TIMEOUT_S},
        check=ConnectionPool.check_connection,
    )


def get_pool(request: Request) -> ConnectionPool:
    """FastAPI dependency: the pool the app opened in its lifespan."""
    return request.app.state.pool


def get_conn(request: Request) -> Iterator[Connection]:
    """FastAPI dependency: a connection for one request, autocommit off."""
    pool = get_pool(request)
    conn = pool.getconn()
    try:
        yield conn
    finally:
        pool.putconn(conn)
