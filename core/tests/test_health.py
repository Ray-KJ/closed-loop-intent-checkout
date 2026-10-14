"""Readiness must reflect the actual database connection, not just a running process."""

from unittest.mock import MagicMock

import psycopg
from fastapi.testclient import TestClient

from core.app import app


def test_health_runs_a_query(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://example/test")
    connect = MagicMock()
    monkeypatch.setattr(psycopg, "connect", connect)
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "reachable"}
    connect.assert_called_once_with("postgresql://example/test", connect_timeout=3)
    connect.return_value.__enter__.return_value.execute.assert_called_once_with("SELECT 1")


def test_database_failure_returns_unavailable(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://example/test")
    monkeypatch.setattr(psycopg, "connect", MagicMock(side_effect=psycopg.OperationalError()))
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "error", "database": "unreachable"}


def test_missing_database_configuration_is_not_ready(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 503
