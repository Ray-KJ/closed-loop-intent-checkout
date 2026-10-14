"""An unavailable model must never look like a passing purchase check."""

import pytest
from fastapi.testclient import TestClient

from llm_service.app import app


def test_health_distinguishes_liveness_from_model_readiness():
    with TestClient(app) as client:
        assert client.get("/health").json() == {
            "status": "ok", "service": "llm", "model": "not_configured"
        }


@pytest.mark.parametrize("path", ["/parse", "/agent/step", "/judge"])
def test_unimplemented_model_calls_fail_explicitly(path):
    with TestClient(app) as client:
        response = client.post(path, json={})
        assert response.status_code == 501
        assert "not implemented" in response.json()["detail"]
