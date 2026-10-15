"""Alembic environment for Core: online only, one URL, psycopg 3.

The URL comes from the caller when one is passed in (config.attributes["database_url"],
which needs none of set_main_option's %-escaping), else from DATABASE_URL via
core.settings. Never from alembic.ini. Callers pass the plain postgresql:// URL that
psycopg takes; the psycopg 3 dialect is chosen here.
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from core import settings
from core.db import CONNECT_TIMEOUT_S

config = context.config

if config.config_file_name is not None:
    # Keep loggers that already exist (pytest's capture among them) working.
    fileConfig(config.config_file_name, disable_existing_loggers=False)


def sqlalchemy_url(url: str) -> str:
    for scheme in ("postgresql://", "postgres://"):
        if url.startswith(scheme):
            return "postgresql+psycopg://" + url.removeprefix(scheme)
    raise ValueError(f"expected a postgresql:// URL, got {url.split(':', 1)[0]}://...")


def run_migrations() -> None:
    url = config.attributes.get("database_url") or settings.database_url()
    engine = create_engine(
        sqlalchemy_url(url),
        poolclass=NullPool,
        connect_args={"connect_timeout": CONNECT_TIMEOUT_S},
    )
    try:
        with engine.connect() as connection:
            context.configure(connection=connection)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    raise NotImplementedError("Offline (--sql) mode is not supported; run against a database.")
run_migrations()
