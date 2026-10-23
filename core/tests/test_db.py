"""Connections and transactions (D13).

Pool connections are autocommit, so `with conn.transaction():` is the real transaction:
the write-after-read test fails if a read before the block can turn it into a savepoint
that never commits (what happens with autocommit off).
"""

import time

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from core.db import CONNECT_KWARGS, NotInTransactionError, make_pool, require_transaction


def test_write_after_read_is_committed(client, test_database_url):
    pool = client.app.state.pool
    conn = pool.getconn()
    try:
        assert conn.autocommit
        conn.execute("DROP TABLE IF EXISTS txn_probe")
        conn.execute("CREATE TABLE txn_probe (x int)")
        try:
            # The read: with autocommit off, this would open an implicit transaction.
            assert conn.execute("SELECT count(*) FROM txn_probe").fetchone()[0] == 0
            with conn.transaction():
                require_transaction(conn)
                conn.execute("INSERT INTO txn_probe VALUES (1)")

            with psycopg.connect(test_database_url, **CONNECT_KWARGS) as other:
                rows = other.execute("SELECT x FROM txn_probe").fetchall()
            assert rows == [(1,)], "the write in conn.transaction() was not committed"
        finally:
            conn.execute("DROP TABLE IF EXISTS txn_probe")
    finally:
        pool.putconn(conn)


def test_require_transaction_raises_outside_a_transaction(client):
    pool = client.app.state.pool
    conn = pool.getconn()
    try:
        with pytest.raises(NotInTransactionError):
            require_transaction(conn)
        with conn.transaction():
            require_transaction(conn)  # inside a block: no error
        with pytest.raises(NotInTransactionError):
            require_transaction(conn)
    finally:
        pool.putconn(conn)


def test_connect_to_silent_socket_times_out(silent_url):
    start = time.monotonic()
    with pytest.raises(psycopg.OperationalError):
        psycopg.connect(silent_url, **CONNECT_KWARGS)
    elapsed = time.monotonic() - start
    assert elapsed < 5, f"connect took {elapsed:.1f} s; connect_timeout is not set"
    # A refusal would be instant; this shows the socket really was silent and the timeout
    # is what ended the wait.
    assert elapsed >= 2, f"connect failed after {elapsed:.1f} s, before any timeout"


def _isolation(conn: psycopg.Connection) -> str:
    return conn.execute("SHOW transaction_isolation").fetchone()[0]


def test_pool_pins_read_committed(test_database_url):
    # The database's own default says repeatable read; the pool's connections must not.
    # Tests run serially and the test database is recreated each session, so the
    # temporary default cannot outlive the finally.
    database = sql.Identifier(conninfo_to_dict(test_database_url)["dbname"])
    with psycopg.connect(test_database_url, **CONNECT_KWARGS) as admin:
        admin.execute(
            sql.SQL(
                "ALTER DATABASE {} SET default_transaction_isolation = 'repeatable read'"
            ).format(database)
        )
        try:
            with psycopg.connect(test_database_url, connect_timeout=3, autocommit=True) as control:
                assert _isolation(control) == "repeatable read", (
                    "the ALTER DATABASE did not take effect, so this test proves nothing"
                )
            pool = make_pool(test_database_url, min_size=1)
            pool.open(wait=True)
            try:
                with pool.connection() as conn:
                    level = _isolation(conn)
            finally:
                pool.close()
            assert level == "read committed", f"pin_read_committed: pool connection reads {level}"
        finally:
            admin.execute(
                sql.SQL("ALTER DATABASE {} RESET default_transaction_isolation").format(database)
            )
