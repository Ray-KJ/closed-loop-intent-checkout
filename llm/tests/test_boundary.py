"""An unavailable model must never look like a passing purchase check."""

import pytest
from fastapi.testclient import TestClient

from llm_service.app import create_app
from llm_service.settings import GroqSettings


def test_health_distinguishes_liveness_from_model_readiness():
    with TestClient(create_app(GroqSettings())) as client:
        assert client.get("/health").json() == {
            "status": "ok",
            "service": "llm",
            "model": "not_configured",
            "provider": "groq",
            "provider_configured": False,
            "capabilities": ["parse", "judge"],
        }


@pytest.mark.parametrize("api_key", ["", "test-only-key"])
@pytest.mark.parametrize("path", ["/agent/step"])
def test_unimplemented_model_calls_fail_explicitly(path, api_key):
    with TestClient(create_app(GroqSettings(api_key=api_key))) as client:
        response = client.post(path, json={})
        assert response.status_code == 501
        assert "not implemented" in response.json()["detail"]


def test_health_does_not_call_provider_or_claim_business_routes_are_ready(monkeypatch):
    def unexpected_request(*args, **kwargs):
        pytest.fail("Liveness must not make a provider request")

    monkeypatch.setattr("httpx.Client.send", unexpected_request)
    # TestClient also uses httpx, so invoke the route directly here.
    app = create_app(GroqSettings(api_key="test-only-key", model="test-model"))
    route = next(route for route in app.routes if getattr(route, "path", None) == "/health")
    health = route.endpoint()
    assert health["model"] == "test-model"
    assert health["provider_configured"] is True
    assert health["capabilities"] == ["parse", "judge"]
    assert "test-only-key" not in str(health)
