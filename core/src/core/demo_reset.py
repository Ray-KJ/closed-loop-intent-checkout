"""Reset the demo database: empty it, so `alembic upgrade head` rebuilds it from nothing.

`python -m core.demo_reset` runs in `make demo-reset`, before migrate, import, trap and
seed. It drops the `public` schema with everything in it (tables, sequences, functions,
types and the `vector` extension) and creates it again empty, in one transaction. Rows are
not deleted one by one: the ledger refuses UPDATE and DELETE (D12), and the demo users come
back with the migrations. The database itself is not dropped: that needs a connection to
another database, and the stack's database must stay where its URL points.

It touches only the database its URL names. It never connects to any other (no
`postgres` maintenance database), refuses a URL that names no database (libpq would then
default to the user's name, `postgres`) or a protected one, and checks the server's
`current_database()` before it drops anything. A lock held elsewhere fails the reset after
5 s instead of hanging; any failure rolls back and leaves the database as it was.

Lines marked `# rule:` are each guarded by a deletion test.
"""

import sys

import psycopg
from psycopg.conninfo import conninfo_to_dict

from core import settings
from core.db import CONNECT_KWARGS

PROTECTED_DATABASES = frozenset({"postgres", "template0", "template1"})

_DROP_PUBLIC = "DROP SCHEMA IF EXISTS public CASCADE"
# The owner and grant of a fresh PostgreSQL 16 database's `public`. IF NOT EXISTS keeps the
# statement harmless if the drop is missing. Two statements, so sent without parameters.
_CREATE_PUBLIC = (
    "CREATE SCHEMA IF NOT EXISTS public AUTHORIZATION pg_database_owner;"
    " GRANT USAGE ON SCHEMA public TO PUBLIC"
)


class ResetRefused(ValueError):
    """The URL names no database or a protected one, or the server named another."""


def _require_dbname(name: str | None) -> None:
    if not name:
        raise ResetRefused("database URL names no database; refusing to reset")


def _refuse_protected(name: str | None) -> None:
    if name in PROTECTED_DATABASES:
        raise ResetRefused(f"refusing to reset protected database {name!r}")


def reset_database(url: str) -> str:
    """Drop and recreate `public` in the database `url` names; return that name.

    Both guards run before any connection. A database error (connection refused, lock
    timeout) propagates unchanged.
    """
    name = conninfo_to_dict(url).get("dbname")
    _require_dbname(name)  # rule: require_dbname
    _refuse_protected(name)  # rule: refuse_protected
    with psycopg.connect(url, **CONNECT_KWARGS) as conn, conn.transaction():
        conn.execute("SET LOCAL lock_timeout = '5s'")
        actual = conn.execute("SELECT current_database()").fetchone()[0]
        if actual != name:
            raise ResetRefused(f"connected to {actual!r}, not {name!r}; refusing to reset")
        conn.execute(_DROP_PUBLIC)  # rule: drop_public
        conn.execute(_CREATE_PUBLIC)  # rule: create_public
    return name


def main(argv: list[str]) -> int:
    if argv:
        print("usage: python -m core.demo_reset", file=sys.stderr)
        return 2
    try:
        name = reset_database(settings.database_url())
    except (ResetRefused, psycopg.Error) as e:
        first_line = (str(e).splitlines() or [""])[0]
        print(f"reset failed: {type(e).__name__}: {first_line}", file=sys.stderr)
        return 1
    print(f"reset {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
