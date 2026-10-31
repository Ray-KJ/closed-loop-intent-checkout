"""Live endpoint checkers must not time out before the coordinated service budget."""

import importlib

import httpx
import pytest


@pytest.mark.parametrize(
    "name",
    ["check_parse", "check_collection", "check_agent", "check_demo_parse", "check_demo_judge"],
)
def test_live_checker_waits_50_seconds_without_replaying_a_failed_call(monkeypatch, name):
    module = importlib.import_module(f"llm_service.{name}")
    real_client = httpx.Client
    requests = []

    def handler(request):
        requests.append(request)
        assert request.extensions["timeout"]["read"] == 50
        return httpx.Response(503, json={"detail": {"reasons": ["llm_unavailable"]}})

    def client(**kwargs):
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(module.httpx, "Client", client)
    monkeypatch.setattr("sys.argv", [name])
    assert module.main() == 1
    assert len(requests) == 1
