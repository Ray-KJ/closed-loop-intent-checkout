"""The app object and GET /health (D3, D8).

The unreachable case points the app at a socket that accepts TCP but never answers, so the
connection hangs until connect_timeout. A closed port would refuse at once and prove
nothing about the timeouts. It binds 127.0.0.1 explicitly: psycopg applies
connect_timeout per address, and `localhost` can resolve to two.
"""

import socket
import time

from fastapi.testclient import TestClient

from core.app import create_app

# Port 1 on loopback: nothing listens, so connects are refused at once and no database is
# reached.
REFUSED_URL = "postgresql://postgres:dev@127.0.0.1:1/x"


def test_app_starts():
    app = create_app(REFUSED_URL, pool_min_size=1)
    with TestClient(app) as client:
        # The pool is set only by the lifespan, so this shows startup ran to the end, with
        # the database down.
        assert app.state.pool is not None
        assert client.get("/no-such-path").status_code == 404


def test_health_reports_database_reachable(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "reachable"}


def test_health_reports_database_unreachable():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen(1)
        port = silent.getsockname()[1]
        app = create_app(f"postgresql://postgres:dev@127.0.0.1:{port}/x", pool_min_size=1)
        with TestClient(app) as client:
            start = time.monotonic()
            response = client.get("/health")
            elapsed = time.monotonic() - start
    assert response.status_code == 503
    assert response.json() == {"status": "error", "database": "unreachable"}
    assert elapsed < 5, f"503 took {elapsed:.1f} s; the timeouts are not set"
