"""Settings read from the environment, in one place.

Each setting comes from the process environment first and from core/.env only if the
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


def _setting(name: str, default: str) -> str:
    """The environment's value, else core/.env's, else the default. Never raises."""
    return os.environ.get(name) or dotenv_values(ENV_FILE).get(name) or default


@cache
def webauthn_rp_id() -> str:
    """The WebAuthn relying-party ID (contracts §8)."""
    return _setting("WEBAUTHN_RP_ID", "localhost")


@cache
def webauthn_rp_name() -> str:
    return _setting("WEBAUTHN_RP_NAME", "Closed-Loop Intent Checkout")


@cache
def webauthn_origins() -> list[str]:
    """The allowed origins, from a comma-separated WEBAUTHN_ORIGINS; blank entries dropped."""
    raw = _setting("WEBAUTHN_ORIGINS", "http://localhost:5173")
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


@cache
def llm_service_url() -> str:
    """The LLM service's base URL (D5)."""
    return _setting("LLM_SERVICE_URL", "http://127.0.0.1:8001")


def catalog_images_dir() -> Path:
    """The prepared catalog's images folder; read on every call, so a test can set it."""
    default = CORE_DIR.parent / "data" / "catalog" / "images"
    return Path(_setting("CATALOG_IMAGES_DIR", str(default)))
