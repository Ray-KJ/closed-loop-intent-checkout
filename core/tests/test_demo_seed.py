"""Demo funds: each demo user gets DEMO_BALANCE from `seed`, once (D38, proposal C16).

Every test runs on the branch's scratch database, recreated empty and migrated to head, so
the demo users from migration 0005 are there and the ledger starts empty.
"""

import os
import secrets
import subprocess
import sys

import psycopg
import pytest

from core import testdb
from core.db import CONNECT_KWARGS
from core.demo_seed import DEMO_BALANCE, DEMO_USERS, seed_demo_funds


@pytest.fixture
def scratch(scratch_database_url):
    testdb.migrate(scratch_database_url)
    return scratch_database_url


def _connect(url):
    return psycopg.connect(url, **CONNECT_KWARGS)


def _balance(conn, user_id):
    return conn.execute(
        "SELECT coalesce(sum(amount), 0)::bigint FROM ledger_entries WHERE account = %s",
        ["wallet:" + user_id],
    ).fetchone()[0]


def _count(conn, query):
    return conn.execute(query).fetchone()[0]


def _seed_transfers(conn):
    return _count(conn, "SELECT count(*) FROM ledger_transfers WHERE kind = 'seed'")


def _run_cli(database_url):
    return subprocess.run(
        [sys.executable, "-m", "core.demo_seed"],
        env={**os.environ, "DATABASE_URL": database_url},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_seed_gives_each_demo_user_the_balance(scratch):
    with _connect(scratch) as conn:
        extra = "usr_t" + secrets.token_hex(8)
        conn.execute("INSERT INTO users (user_id, name) VALUES (%s, 'Extra')", [extra])
        assert [_balance(conn, u) for u in (*DEMO_USERS, extra)] == [0, 0, 0, 0]
        assert _seed_transfers(conn) == 0

        balances = seed_demo_funds(conn)

        ledger = {user_id: _balance(conn, user_id) for user_id in DEMO_USERS}
        assert ledger == dict.fromkeys(DEMO_USERS, DEMO_BALANCE)
        assert balances == ledger
        assert _seed_transfers(conn) == 3
        assert _balance(conn, extra) == 0


def test_second_seed_credits_nothing(scratch):
    with _connect(scratch) as conn:
        first = seed_demo_funds(conn)

        def state():
            return (
                _count(conn, "SELECT count(*) FROM ledger_transfers"),
                _count(conn, "SELECT count(*) FROM ledger_entries"),
                [_balance(conn, user_id) for user_id in DEMO_USERS],
            )

        before = state()
        assert before[0] == 3

        second = seed_demo_funds(conn)

        assert state() == before, "second seed credited again"
        assert second == first


def test_seed_cli_runs_twice(scratch):
    for _ in range(2):
        result = _run_cli(scratch)
        assert result.returncode == 0, result.stderr

    with _connect(scratch) as conn:
        assert [_balance(conn, user_id) for user_id in DEMO_USERS] == [DEMO_BALANCE] * 3
        assert _seed_transfers(conn) == 3
