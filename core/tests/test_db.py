"""Connections and transactions (D13).

Pool connections are autocommit, so `with conn.transaction():` is the real transaction:
the write-after-read test fails if a read before the block can turn it into a savepoint
that never commits (what happens with autocommit off).
"""

import time

import psycopg
import pytest

from core.db import CONNECT_KWARGS, NotInTransactionError, require_transaction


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
