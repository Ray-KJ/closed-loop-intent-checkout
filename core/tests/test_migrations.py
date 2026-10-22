"""Migrations: forward only, hand-written SQL, and which URL Alembic uses (Q2, Q3).

Each test gets its own freshly created, empty scratch database (scratch_database_url), and
first asserts it is empty of what it checks for, so no test can pass on leftovers. No test
changes the environment; the fallback test sets DATABASE_URL in a subprocess's own env.
"""

import os
import subprocess
import sys
from urllib.parse import urlsplit

import psycopg
import pytest
from alembic import command
from alembic.script import ScriptDirectory

from core import settings, testdb


def _versions(url: str) -> list[str] | None:
    """alembic_version's rows, or None if the table does not exist."""
    with psycopg.connect(url, connect_timeout=3) as conn:
        if conn.execute("SELECT to_regclass('public.alembic_version')").fetchone()[0] is None:
            return None
        return [row[0] for row in conn.execute("SELECT version_num FROM alembic_version")]


def _has_vector(url: str) -> bool:
    with psycopg.connect(url, connect_timeout=3) as conn:
        row = conn.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'").fetchone()
        return row is not None


def test_migrations_apply_to_empty_database(scratch_database_url):
    assert not _has_vector(scratch_database_url)
    assert _versions(scratch_database_url) is None

    testdb.migrate(scratch_database_url)

    assert _versions(scratch_database_url) == ["0008"]
    assert _has_vector(scratch_database_url)


def test_second_migration_run_changes_nothing(scratch_database_url):
    testdb.migrate(scratch_database_url)
    before = testdb.schema_snapshot(scratch_database_url)

    testdb.migrate(scratch_database_url)
    after = testdb.schema_snapshot(scratch_database_url)

    # Guard against two empty snapshots comparing equal.
    assert "alembic_version 0008" in before.splitlines()
    assert any(line.startswith("extension vector ") for line in before.splitlines())
    assert after == before


def test_caller_url_overrides_database_url(scratch_database_url):
    # DATABASE_URL is left naming the dev database; the URL given to Alembic must win.
    dev_name = urlsplit(settings.database_url()).path.lstrip("/")
    assert urlsplit(scratch_database_url).path.lstrip("/") != dev_name
    assert _versions(scratch_database_url) is None

    command.upgrade(testdb.alembic_config(scratch_database_url), "head")

    assert _versions(scratch_database_url) == ["0008"]
    assert _has_vector(scratch_database_url)


def test_database_url_used_when_no_url_given(scratch_database_url):
    assert _versions(scratch_database_url) is None

    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=settings.CORE_DIR,
        env={**os.environ, "DATABASE_URL": scratch_database_url},
        check=True,
        capture_output=True,
        timeout=60,
    )

    assert _versions(scratch_database_url) == ["0008"]


def test_downgrade_is_refused(scratch_database_url):
    testdb.migrate(scratch_database_url)
    before = testdb.schema_snapshot(scratch_database_url)

    with pytest.raises(NotImplementedError):
        command.downgrade(testdb.alembic_config(scratch_database_url), "-1")

    # The failed downgrade ran in Alembic's transaction, so nothing changed.
    assert _versions(scratch_database_url) == ["0008"]
    assert testdb.schema_snapshot(scratch_database_url) == before


def test_migrations_have_one_head():
    # Reads the migration files only; opens no connection, so it runs with Postgres stopped.
    assert (testdb.ALEMBIC_INI.parent / "migrations" / "versions" / "0008_run_events.py").exists()

    heads = ScriptDirectory.from_config(testdb.alembic_config()).get_heads()

    assert heads == ["0008"]
