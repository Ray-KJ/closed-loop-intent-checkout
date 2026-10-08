"""Settings read from the environment, in one place.

DATABASE_URL comes from the process environment first and from core/.env only if the
variable is unset, so a caller that sets it (a test subprocess, a shell) always wins. The
file is read without writing to os.environ. Nothing here runs at import: the app, Alembic
and the tests can import this module with no database configured.
"""

import os
from functools import cache
from pathlib import Path

from dotenv import dotenv_values

# core/ (this file is core/src/core/settings.py; uv installs core in editable mode)
CORE_DIR = Path(__file__).resolve().parents[2]
ENV_FILE = CORE_DIR / ".env"


class SettingsError(RuntimeError):
    """A required setting is missing."""


@cache
def database_url() -> str:
    """The dev database URL, `postgresql://...`, the same form psycopg takes."""
    url = os.environ.get("DATABASE_URL") or dotenv_values(ENV_FILE).get("DATABASE_URL")
    if not url:
        raise SettingsError(
            f"DATABASE_URL is not set. Set it in the environment or in {ENV_FILE} "
            "(copy .env.example to .env)."
        )
    return url
