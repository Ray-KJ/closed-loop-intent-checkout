"""Offline tests for the optional local adapter; no providers, DB or server writes."""

import copy
import json

import collection_preview
import httpx
import pytest
from collection_preview import create_app
from fastapi.testclient import TestClient

OPTIONS = {
    "categories": ["Trousers", "T-shirt", "Dress"],
    "colors": ["Black", "White", "Dark Blue"],
    "sizes": ["XS", "S", "M", "L", "XL"],
}
PAYLOAD = {
    "raw_request": "light colors, SGD 50 total",
    "current": None,
    "confirmed_fields": [],
    "pending_switch": False,
}
RESULT = {
    "draft": {
        "slots": [
            {
                "id": "slot1",
                "hard": {
                    "category": None,
                    "color": ["White"],
                    "size": None,
                    "qty": None,
                    "max_price": None,
                },
                "soft": [],
            }
        ],
        "max_total": 5000,
    },
    "status": "needs_input",
    "confirmed_fields": ["slot1.hard.color", "max_total"],
    "missing_fields": ["slot1.hard.category", "slot1.hard.size", "slot1.hard.qty"],
    "reply": "I suggest White. What type, size and quantity?",
}


def client(handler):
    return TestClient(
        create_app(
            client_factory=lambda: httpx.Client(
                transport=httpx.MockTransport(handler),
                follow_redirects=False,
            )
        )
    )


def test_authenticates_through_core_then_supplies_current_catalog_to_llm():
    calls = []

    def handler(request):
        calls.append((request.method, str(request.url)))
        if request.url.host == "core":
            assert request.url.path == "/catalog/options"
            assert request.headers["X-Demo-User"] == "usr_01"
            return httpx.Response(200, json=OPTIONS)
        assert request.url.host == "llm" and request.url.path == "/parse"
        body = json.loads(request.content)
        assert body["mode"] == "collect" and body["current"] is None
        assert body["catalog_options"] == OPTIONS
        assert body["confirmed_fields"] == [] and body["pending_switch"] is False
        assert "authorization" not in request.headers
        return httpx.Response(200, json=RESULT)

    with client(handler) as app:
        response = app.post("/intents/collect", headers={"X-Demo-User": "usr_01"}, json=PAYLOAD)
    assert response.status_code == 200
    assert response.json() == RESULT
    assert calls == [("GET", "http://core:8000/catalog/options"), ("POST", "http://llm:8001/parse")]


def test_default_preview_client_leaves_time_for_the_45_second_llm_budget(monkeypatch):
    real_client = httpx.Client
    upstream = []

    def handler(request):
        upstream.append(request)
        assert request.extensions["timeout"]["read"] == 50
        assert request.extensions["timeout"]["connect"] == 3
        return httpx.Response(200, json=OPTIONS if request.url.host == "core" else RESULT)

    def client(**kwargs):
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    app = create_app()
    monkeypatch.setattr(collection_preview.httpx, "Client", client)
    with TestClient(app) as browser:
        response = browser.post("/intents/collect", headers={"X-Demo-User": "usr_01"}, json=PAYLOAD)
    assert response.status_code == 200 and response.json() == RESULT
    assert [request.url.path for request in upstream] == ["/catalog/options", "/parse"]


def test_unknown_identity_never_calls_llm():
    def handler(request):
        assert request.url.host == "core"
        return httpx.Response(401)

    with client(handler) as app:
        response = app.post("/intents/collect", headers={"X-Demo-User": "unknown"}, json=PAYLOAD)
    assert response.status_code == 401


@pytest.mark.parametrize(
    "path", ["/intents", "/intents/one/sign", "/intents/one/run", "/wallet/demo-funds"]
)
def test_no_purchase_signing_or_wallet_routes_exist(path):
    def handler(request):
        pytest.fail("Non-chat routes must never reach Core or LLM")

    with client(handler) as app:
        assert app.post(path, json={}).status_code == 404
        assert app.get("/health").json()["purchases"] is False


@pytest.mark.parametrize("host,status", [("core", 503), ("llm", 429), ("llm", 500)])
def test_upstream_failure_is_not_a_fake_success_or_raw_error_leak(host, status):
    def handler(request):
        if request.url.host == host:
            return httpx.Response(status, text="private provider text must not be forwarded")
        return httpx.Response(200, json=OPTIONS)

    with client(handler) as app:
        response = app.post("/intents/collect", headers={"X-Demo-User": "usr_01"}, json=PAYLOAD)
    assert response.status_code == 503
    assert "private provider" not in response.text


def test_invalid_confirmations_never_call_llm():
    def handler(request):
        assert request.url.host == "core"
        return httpx.Response(200, json=OPTIONS)

    with client(handler) as app:
        response = app.post(
            "/intents/collect",
            headers={"X-Demo-User": "usr_01"},
            json={
                **PAYLOAD,
                "confirmed_fields": ["missing.hard.qty"],
            },
        )
    assert response.status_code == 422


def test_no_synthetic_result_is_returned_for_a_malformed_model_response():
    def handler(request):
        return httpx.Response(
            200, json=OPTIONS if request.url.host == "core" else {"reply": "ready"}
        )

    with client(handler) as app:
        response = app.post("/intents/collect", headers={"X-Demo-User": "usr_01"}, json=PAYLOAD)
    assert response.status_code == 503


def test_deferred_size_alternatives_are_refused_before_any_upstream_call():
    result = copy.deepcopy(RESULT)
    result["draft"]["slots"][0]["hard"]["size_allowlist"] = ["M", "S"]
    result["confirmed_fields"].append("slot1.hard.size_allowlist")
    result["missing_fields"] = ["slot1.hard.category", "slot1.hard.qty", "size_support"]

    def handler(request):
        pytest.fail("Unsupported sizes must not reach Core or LLM")

    with client(handler) as app:
        response = app.post(
            "/intents/collect",
            headers={"X-Demo-User": "usr_01"},
            json={
                **PAYLOAD,
                "current": result["draft"],
                "confirmed_fields": result["confirmed_fields"],
            },
        )
    assert response.status_code == 422


def test_old_wrapper_route_is_not_available():
    with client(lambda request: pytest.fail("Unexpected upstream request")) as app:
        assert (
            app.post("/intents/parse", headers={"X-Demo-User": "usr_01"}, json=PAYLOAD).status_code
            == 404
        )
