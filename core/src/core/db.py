"""The connection pool, and how routes get a connection from it (D4, D8, D13).

One pool per app, opened in the app's lifespan. Both waits are set here and never left to
library defaults: connect_timeout bounds one connection attempt, and the pool's timeout
bounds how long getconn waits for a free connection. A down database therefore costs a
caller about CONNECT_TIMEOUT_S seconds, not a hang.

Connections are autocommit, and transactions are explicit (D13): every multi-statement or
locking operation runs inside `with conn.transaction(): ...`, which sends BEGIN and COMMIT
(or ROLLBACK on an exception). Autocommit is what makes that block the real transaction.
With autocommit off, any earlier statement (even a read) opens an implicit transaction,
and psycopg then turns the block into a savepoint that only RELEASEs, so its writes are
never committed. Functions that move money or state call require_transaction(conn) first,
so running one outside a block raises instead of committing statement by statement.

Every connection is pinned to READ COMMITTED at connect time, which outranks database and
role defaults: every lock order in Core (checkout, ship, deliver, revoke, the price drop)
relies on a statement after a lock wait seeing what the lock holder committed (C31).

Nothing here assumes a request: the background worker (D15) can call make_pool and
getconn directly.
"""

from collections.abc import Iterator

from fastapi import Request
from psycopg import Connection
from psycopg.pq import TransactionStatus
from psycopg_pool import ConnectionPool

CONNECT_TIMEOUT_S = 3
POOL_TIMEOUT_S = 3
# Every connection the pool opens is made with these. libpq splits `options` on unescaped
# spaces, so the space in the level is backslash-escaped.
CONNECT_KWARGS = {
    "connect_timeout": CONNECT_TIMEOUT_S,
    "autocommit": True,
    "options": "-c default_transaction_isolation=read\\ committed",  # rule: pin_read_committed
}


class NotInTransactionError(RuntimeError):
    """A function that must run inside conn.transaction() was called outside one."""


def require_transaction(conn: Connection) -> None:
    """Raise unless conn is inside a transaction. Money and state functions call it first."""
    if conn.info.transaction_status != TransactionStatus.INTRANS:
        raise NotInTransactionError(
            "must run inside `with conn.transaction():` (connections are autocommit)"
        )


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
        kwargs=CONNECT_KWARGS,
        check=ConnectionPool.check_connection,
    )


def get_pool(request: Request) -> ConnectionPool:
    """FastAPI dependency: the pool the app opened in its lifespan."""
    return request.app.state.pool


def get_conn(request: Request) -> Iterator[Connection]:
    """FastAPI dependency: an autocommit connection for one request.

    putconn rolls back a connection returned inside a transaction, which only happens if a
    `with conn.transaction():` block was left without its exit running.
    """
    pool = get_pool(request)
    conn = pool.getconn()
    try:
        yield conn
    finally:
        pool.putconn(conn)
