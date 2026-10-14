"""Minimal service entry point. Database and purchase features come in later work."""

import os

import psycopg
from fastapi import FastAPI
from fastapi.responses import JSONResponse

app = FastAPI(title="Core development scaffold", version="0.1.0")


@app.get("/health", response_model=None)
def health() -> dict[str, str] | JSONResponse:
    database_url = os.environ.get("DATABASE_URL")
    if database_url:
        try:
            with psycopg.connect(database_url, connect_timeout=3) as connection:
                connection.execute("SELECT 1")
            return {"status": "ok", "database": "reachable"}
        except psycopg.OperationalError:
            pass
    return JSONResponse(
        status_code=503, content={"status": "error", "database": "unreachable"}
    )
