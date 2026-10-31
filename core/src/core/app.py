"""The Core app (D3, D4). Start it with `uv run uvicorn core.app:app`.

create_app builds the app around one database: the given conninfo, or DATABASE_URL when
none is given. The URL is read when the app starts, not at import, so importing this module
needs no database. Tests call create_app with the test database's URL.

The lifespan also opens one httpx client for the LLM service (D5), with a fixed timeout so
a hung service costs a request at most LLM_TIMEOUT_S; tests pass a fake transport. `clock`
is the only source of the time for routes (core.users.now); tests pass a settable one.
`agent` proposes each step of a run; it defaults to the LLM service's `/agent/step` over
the app's client (llm.LLMAgent), and tests pass their own.

Before serving any request, the lifespan fails every run a restart left `running`
(runs.fail_interrupted), synchronously, so it never fails a run this process started. That
assumes one Core process per database, since nothing marks which process owns a run: run one
Core per database and never add `--workers`. Two cases skip the sweep with a warning and Core
starts anyway: a database unreachable at startup, and a database with no `runs` table (not
migrated, so it can hold no running run). Any other error from the sweep, a different missing
table included, stops startup.
"""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import httpx
from fastapi import FastAPI
from psycopg import OperationalError
from psycopg_pool import PoolTimeout

from core import llm, runs, settings
from core.agent import Agent
from core.db import make_pool
from core.routes import ROUTERS

LLM_TIMEOUT_S = 50

_log = logging.getLogger(__name__)
# The database is unreachable at startup: the sweep is skipped and Core starts anyway.
_DATABASE_DOWN = (PoolTimeout, OperationalError)


def _system_clock() -> datetime:
    return datetime.now(UTC)


def create_app(
    conninfo: str | None = None,
    *,
    pool_min_size: int = 4,
    llm_transport: httpx.BaseTransport | None = None,
    clock: Callable[[], datetime] | None = None,
    agent: Agent | None = None,
    events_poll_s: float = 0.5,
    events_keepalive_s: float = 15.0,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pool = make_pool(conninfo or settings.database_url(), min_size=pool_min_size)
        pool.open(wait=False)
        app.state.pool = pool
        try:
            try:
                with pool.connection() as conn:
                    swept = []
                    swept = runs.fail_interrupted(conn, now=app.state.clock())  # noqa: E501  # rule: sweep_at_startup
            except _DATABASE_DOWN:  # rule: sweep_survives_database_down
                _log.warning("database unreachable at startup: runs left running were not failed")
            except runs.RunsTableMissing:  # rule: sweep_skips_unmigrated
                _log.warning("no runs table at startup (database not migrated): sweep skipped")
            else:
                if swept:
                    _log.warning(
                        "failed %d run(s) a restart cut off, as internal_error: %s",
                        len(swept),
                        ", ".join(swept),
                    )
            with httpx.Client(
                base_url=settings.llm_service_url(),
                transport=llm_transport,
                timeout=LLM_TIMEOUT_S,
            ) as llm_client:
                app.state.llm = llm_client
                app.state.agent = agent if agent is not None else llm.LLMAgent(llm_client)  # noqa: E501  # rule: http_agent_default
                yield
        finally:
            pool.close()

    app = FastAPI(title="Core", lifespan=lifespan)
    app.state.clock = clock or _system_clock
    app.state.agent = agent
    app.state.events_poll_s = events_poll_s
    app.state.events_keepalive_s = events_keepalive_s
    for router in ROUTERS:
        app.include_router(router)
    return app


app = create_app()
