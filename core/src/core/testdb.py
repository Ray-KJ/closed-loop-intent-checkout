"""Test databases: one per branch, on the same server as the dev database.

Tests never touch the dev database. The test database's URL is the dev URL with only the
database name swapped for one derived from the git branch, so each worktree gets its own.
Create and drop go through the `postgres` maintenance database in autocommit mode, because
Postgres refuses CREATE DATABASE and DROP DATABASE inside a transaction. Every drop goes
through drop_test_database, which refuses any name that is not a test database's.

schema_snapshot is the dev-schema check's evidence: run it before and after the test
suite and diff the two. From the command line:

    uv run python -m core.testdb snapshot postgresql://postgres:dev@localhost:5432/checkout
"""

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql

from core.db import CONNECT_TIMEOUT_S
from core.settings import CORE_DIR

PREFIX = "checkout_test_"
MAX_IDENTIFIER_BYTES = 63  # Postgres silently cuts longer names to 63 bytes
HASH_CHARS = 8
ALEMBIC_INI = CORE_DIR / "alembic.ini"


class NoBranchError(RuntimeError):
    """The checkout is on a detached HEAD, or git could not say which branch."""


class NotATestDatabaseError(ValueError):
    """A drop was asked for a database whose name does not start with PREFIX."""


def branch_database_name(branch: str, suffix: str = "") -> str:
    """The test database name for a branch: PREFIX + branch, made a valid identifier.

    Every character outside A-Za-z0-9_ becomes `_`, then the whole is lowercased. That
    order keeps one output character per input character: lowercasing first would turn
    some non-ASCII characters into ASCII letters (the Kelvin sign into `k`) or into two
    characters. Past 63 bytes the name is cut and ends with `_` plus the first 8 hex
    characters of sha256(branch), so two long branches with the same start still differ.
    The suffix (for example `_mig`) survives the cut.
    """
    if not branch or branch == "HEAD":
        raise NoBranchError(f"not a branch name: {branch!r}. Check out a branch.")
    full = PREFIX + re.sub(r"[^A-Za-z0-9_]", "_", branch).lower()
    if len(full) + len(suffix) <= MAX_IDENTIFIER_BYTES:
        return full + suffix
    digest = hashlib.sha256(branch.encode()).hexdigest()[:HASH_CHARS]
    keep = MAX_IDENTIFIER_BYTES - len(suffix) - 1 - HASH_CHARS
    return f"{full[:keep]}_{digest}{suffix}"


def current_branch(cwd: Path = CORE_DIR) -> str:
    """The checked-out branch. Raises NoBranchError on a detached HEAD or a git failure.

    TEST_BRANCH, when set and not empty, is used instead and git is not asked: the Core
    container has no git and no .git (make core-check sets TEST_BRANCH=ci).
    """
    if override := os.environ.get("TEST_BRANCH"):
        return override
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as e:
        raise NoBranchError(f"git could not name the branch ({e}). Check out a branch.") from e
    branch = out.stdout.strip()
    if branch == "HEAD":
        raise NoBranchError("HEAD is detached. Check out a branch to run database tests.")
    return branch


def with_database(url: str, name: str) -> str:
    """The same URL with only the database name changed. Stays a URL, which Alembic needs."""
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path="/" + name))


def host_and_port(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.hostname or 'localhost'}:{parts.port or 5432}"


def _maintenance(url: str) -> psycopg.Connection:
    return psycopg.connect(
        with_database(url, "postgres"), autocommit=True, connect_timeout=CONNECT_TIMEOUT_S
    )


def create_test_database(url: str, name: str) -> None:
    """CREATE DATABASE name on the server `url` points at, through `postgres`."""
    with _maintenance(url) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


def drop_test_database(url: str, name: str) -> None:
    """DROP DATABASE IF EXISTS name, only if it is a test database.

    The guard runs before any connection is made. WITH (FORCE) ends sessions left open,
    for example by a test run that was killed.
    """
    if not name.startswith(PREFIX):
        raise NotATestDatabaseError(f"refusing to drop {name!r}: not a {PREFIX}* database")
    with _maintenance(url) as conn:
        conn.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        )


def recreate_test_database(url: str, name: str) -> str:
    """Drop and create `name` empty; return its URL."""
    drop_test_database(url, name)
    create_test_database(url, name)
    return with_database(url, name)


def alembic_config(url: str | None = None) -> Config:
    """Alembic's config; a given URL goes in attributes, which env.py prefers."""
    config = Config(str(ALEMBIC_INI))
    if url is not None:
        config.attributes["database_url"] = url
    return config


def migrate(url: str) -> None:
    """alembic upgrade head against `url`, through Alembic's Python API."""
    command.upgrade(alembic_config(url), "head")


_SNAPSHOT_QUERIES = {
    "extension": "SELECT extname || ' ' || extversion FROM pg_extension",
    "schema": """
        SELECT nspname FROM pg_namespace
        WHERE nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
          AND nspname NOT LIKE 'pg_temp_%' AND nspname NOT LIKE 'pg_toast_temp_%'
    """,
    "table": """
        SELECT table_schema || '.' || table_name || ' ' || table_type
        FROM information_schema.tables
        WHERE table_schema NOT IN ('pg_catalog', 'information_schema')
    """,
    "column": """
        SELECT n.nspname || '.' || c.relname || '.' || a.attname || ' '
               || format_type(a.atttypid, a.atttypmod)
               || CASE WHEN a.attnotnull THEN ' not null' ELSE '' END
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE a.attnum > 0 AND NOT a.attisdropped AND c.relkind IN ('r', 'p', 'v', 'm')
          AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
    """,
    "index": """
        SELECT schemaname || '.' || indexname || ' ' || indexdef FROM pg_indexes
        WHERE schemaname NOT IN ('pg_catalog', 'information_schema')
    """,
    "constraint": """
        SELECT n.nspname || '.' || c.relname || '.' || con.conname || ' '
               || pg_get_constraintdef(con.oid)
        FROM pg_constraint con
        JOIN pg_class c ON c.oid = con.conrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
    """,
}


def schema_snapshot(conninfo: str) -> str:
    """A stable, sorted text listing of the schema, plus alembic_version's rows if present."""
    lines = []
    with psycopg.connect(conninfo, connect_timeout=CONNECT_TIMEOUT_S) as conn:
        for kind, query in _SNAPSHOT_QUERIES.items():
            lines += [f"{kind} {row[0]}" for row in conn.execute(query)]
        if conn.execute("SELECT to_regclass('public.alembic_version')").fetchone()[0]:
            rows = conn.execute("SELECT version_num FROM alembic_version")
            lines += [f"alembic_version {row[0]}" for row in rows]
    return "\n".join(sorted(lines)) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] != "snapshot":
        print("usage: python -m core.testdb snapshot <database-url>", file=sys.stderr)
        return 2
    sys.stdout.write(schema_snapshot(argv[1]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
