"""The Core app (D3, D4). Start it with `uv run uvicorn core.app:app`.

create_app builds the app around one database: the given conninfo, or DATABASE_URL when
none is given. The URL is read when the app starts, not at import, so importing this module
needs no database. Tests call create_app with the test database's URL.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from core import settings
from core.db import make_pool
from core.routes import ROUTERS


def create_app(conninfo: str | None = None, *, pool_min_size: int = 4) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pool = make_pool(conninfo or settings.database_url(), min_size=pool_min_size)
        pool.open(wait=False)
        app.state.pool = pool
        try:
            yield
        finally:
            pool.close()

    app = FastAPI(title="Core", lifespan=lifespan)
    for router in ROUTERS:
        app.include_router(router)
    return app


app = create_app()
