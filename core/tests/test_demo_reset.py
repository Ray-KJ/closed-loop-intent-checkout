"""The demo reset: it empties the one database its URL names, and refuses the rest.

Database tests reset only the branch's scratch database, recreated empty and migrated to
head per test; the session test database is only read. The refusal tests use port 1 on
127.0.0.1, which is closed, so a missing guard fails to connect and touches nothing.
"""

import os
import secrets
import subprocess
import sys

import psycopg
import pytest
from checkout_helpers import insert_mandate
from conftest import T0
from psycopg.conninfo import conninfo_to_dict

from core import testdb
from core.db import CONNECT_KWARGS
from core.demo_reset import ResetRefused, reset_database
from core.demo_seed import DEMO_BALANCE, DEMO_USERS, seed_demo_funds

_TABLES = (
    "SELECT table_schema || '.' || table_name FROM information_schema.tables"
    " WHERE table_schema NOT IN ('pg_catalog', 'information_schema')"
)
_PUBLIC_TABLES = "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"


@pytest.fixture
def scratch(scratch_database_url):
    testdb.migrate(scratch_database_url)
    return scratch_database_url


def _connect(url):
    return psycopg.connect(url, **CONNECT_KWARGS)


def _db_name(url):
    return conninfo_to_dict(url)["dbname"]


def _count(conn, query, params=()):
    return conn.execute(query, params).fetchone()[0]


def _add_run(conn, intent_id, state):
    """A run by SQL: `running`, or completed with outcome `blocked` (the mandate watches)."""
    run_id = "run_t" + secrets.token_hex(8)
    if state == "running":
        conn.execute(
            "INSERT INTO runs (run_id, intent_id, trigger, state, started_at)"
            " VALUES (%s, %s, 'user', 'running', %s)",
            [run_id, intent_id, T0],
        )
    else:
        conn.execute(
            "INSERT INTO runs (run_id, intent_id, trigger, state, outcome, reason, started_at,"
            " ended_at) VALUES (%s, %s, 'user', 'completed', 'blocked', NULL, %s, %s)",
            [run_id, intent_id, T0, T0],
        )


def _runs_in(conn, state, outcome=None):
    if outcome is None:
        return _count(conn, "SELECT count(*) FROM runs WHERE state = %s", [state])
    return _count(
        conn, "SELECT count(*) FROM runs WHERE state = %s AND outcome = %s", [state, outcome]
    )


def _refusal(url):
    """The exception reset_database raised, or None."""
    try:
        reset_database(url)
    except Exception as e:
        return e
    return None


def _run_cli(database_url):
    return subprocess.run(
        [sys.executable, "-m", "core.demo_reset"],
        env={**os.environ, "DATABASE_URL": database_url},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_reset_empties_database_with_running_run(scratch):
    with _connect(scratch) as conn:
        watching = insert_mandate(conn, "usr_01")
        busy = insert_mandate(conn, "usr_01")
        _add_run(conn, watching, "completed")
        _add_run(conn, busy, "running")
        seed_demo_funds(conn)
        assert _runs_in(conn, "running") == 1
        assert _runs_in(conn, "completed", "blocked") >= 1
        assert _count(conn, "SELECT count(*) FROM ledger_entries") > 0

    name = reset_database(scratch)

    with _connect(scratch) as conn:
        assert conn.execute(_TABLES).fetchall() == [], "tables left after reset"
        extensions = [row[0] for row in conn.execute("SELECT extname FROM pg_extension")]
        assert extensions == ["plpgsql"], "extensions left after reset"
        public = "SELECT count(*) FROM pg_namespace WHERE nspname = 'public'"
        assert _count(conn, public) == 1, "public schema missing after reset"
    with _connect(scratch) as conn:
        current = _count(conn, "SELECT current_database()")
        assert current == _db_name(scratch), "database gone after reset"
    assert name == _db_name(scratch)


def test_reset_then_rebuild_is_ready(scratch):
    with _connect(scratch) as conn:
        extra = "usr_t" + secrets.token_hex(8)
        conn.execute("INSERT INTO users (user_id, name) VALUES (%s, 'Extra')", [extra])
        intent_id = insert_mandate(conn, "usr_01")
        _add_run(conn, intent_id, "running")
        assert _count(conn, "SELECT count(*) FROM users WHERE user_id = %s", [extra]) == 1
        assert _count(conn, "SELECT count(*) FROM mandates") == 1
        assert _runs_in(conn, "running") == 1

    reset_database(scratch)
    testdb.migrate(scratch)
    with _connect(scratch) as conn:
        seed_demo_funds(conn)

        users = [row[0] for row in conn.execute("SELECT user_id FROM users ORDER BY user_id")]
        assert users == ["usr_01", "usr_02", "usr_03"]
        for table in ("mandates", "runs", "passkey_credentials", "orders"):
            assert _count(conn, f"SELECT count(*) FROM {table}") == 0, f"{table} not empty"
        balances = [
            _count(
                conn,
                "SELECT coalesce(sum(amount), 0)::bigint FROM ledger_entries WHERE account = %s",
                ["wallet:" + user_id],
            )
            for user_id in DEMO_USERS
        ]
        assert balances == [DEMO_BALANCE] * 3


def test_reset_leaves_other_databases_alone(scratch, test_database_url):
    def users(url):
        with _connect(url) as conn:
            return _count(conn, "SELECT count(*) FROM users")

    before = testdb.schema_snapshot(test_database_url)
    users_before = users(test_database_url)
    assert any(line.startswith("table public.users ") for line in before.splitlines())

    reset_database(scratch)

    assert testdb.schema_snapshot(test_database_url) == before
    assert users(test_database_url) == users_before


def test_reset_refuses_protected_names():
    for url in (
        "postgresql://postgres:x@127.0.0.1:1/postgres",
        "postgresql://postgres:x@127.0.0.1:1/template0",
        "postgresql://postgres:x@127.0.0.1:1/template1",
        "postgresql://postgres:x@127.0.0.1:1/?dbname=postgres",
    ):
        err = _refusal(url)
        assert isinstance(err, ResetRefused), f"wrong error: {type(err).__name__}"
        assert "protected" in str(err), url


def test_reset_refuses_url_without_database():
    for url in ("postgresql://postgres:x@127.0.0.1:1", "postgresql://postgres:x@127.0.0.1:1/"):
        err = _refusal(url)
        assert isinstance(err, ResetRefused), f"wrong error: {type(err).__name__}"
        assert "names no database" in str(err), url


def test_reset_cli_resets_given_database(scratch):
    with _connect(scratch) as conn:
        assert conn.execute(_PUBLIC_TABLES).fetchall() != []

    result = _run_cli(scratch)

    assert result.returncode == 0, result.stderr
    assert "reset " in result.stdout and _db_name(scratch) in result.stdout, result.stdout
    with _connect(scratch) as conn:
        assert conn.execute(_PUBLIC_TABLES).fetchall() == []
