"""429 handling uses the same bounded policy through each real FastAPI endpoint."""

from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from test_agent import payload as agent_payload
from test_agent import provider_response as agent_response
from test_agent import search
from test_collection import black_dress_answer
from test_judge import payload as judge_payload
from test_judge import provider_response as generated_response
from test_judge import rows
from test_parse import provider_response as parse_response
from test_parse import reply

from llm_service import provider
from llm_service.app import create_app
from llm_service.provider import GroqClient
from llm_service.settings import GroqSettings


@pytest.mark.parametrize("case", ["parse", "collect", "judge", "agent"])
@pytest.mark.parametrize(
    "delay,budget,succeeds",
    [
        (None, 18, True),
        (9, 18, True),
        (24, 45, True),
        (31, 45, True),
        (35, 45, True),
        (24, 18, False),
    ],
)
def test_shared_retry_keeps_each_endpoint_shape_and_budget(
    monkeypatch, case, delay, budget, succeeds
):
    waits = []
    clock = SimpleNamespace(now=0.0)

    def sleep(seconds):
        waits.append(seconds)
        clock.now += seconds

    monkeypatch.setattr(provider, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))
    collection = black_dress_answer({"values": [], "quote": ""})
    collection["draft"]["slots"][0]["hard"]["color"] = {
        "base": "selection",
        "groups": [],
        "colors": ["Black"],
        "exclude_groups": [],
        "exclude_colors": [],
    }
    routes = {
        "parse": (
            "/parse",
            {"raw_request": "two black tees M, $25 each, $45 total"},
            lambda: parse_response(reply()),
        ),
        "collect": (
            "/parse",
            {"mode": "collect", "raw_request": "black dress"},
            lambda: generated_response(collection),
        ),
        "judge": ("/judge", judge_payload(), lambda: generated_response({"rows": rows()})),
        "agent": ("/agent/step", agent_payload(), lambda: agent_response(search())),
    }
    path, body, success = routes[case]
    calls = []

    def handler(request):
        calls.append(request.content)
        if len(calls) == 1:
            return httpx.Response(429, headers={} if delay is None else {"Retry-After": str(delay)})
        assert request.extensions["timeout"]["read"] == min(12, budget - clock.now)
        return success()

    app = create_app(
        GroqSettings(api_key="synthetic-key", call_budget_seconds=budget),
        provider_factory=lambda settings: GroqClient(
            settings, transport=httpx.MockTransport(handler)
        ),
    )
    with TestClient(app) as client:
        response = client.post(path, json=body)
    if not succeeds:
        assert response.status_code == 503
        assert response.json() == {"detail": {"reasons": ["llm_unavailable"]}}
        assert len(calls) == 1 and not waits
        return
    assert response.status_code == 200
    assert len(calls) == 2 and calls[0] == calls[1]
    assert waits == [1 if delay is None else delay]
    value = response.json()
    if case == "collect":
        assert value["status"] == "needs_input" and "slot1.hard.size" in value["missing_fields"]
    elif case == "agent":
        assert value == search()
    elif case == "parse":
        assert value == reply()
    else:
        assert isinstance(value, list) and len(value) == 2
