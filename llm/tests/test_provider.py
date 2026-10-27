"""Use a fake HTTP transport: no credentials, paid calls or internet needed."""

import json

import httpx
import pytest
from pydantic import BaseModel, ConfigDict

from llm_service import check_provider
from llm_service.provider import GroqClient, ProviderUnavailable
from llm_service.settings import GroqSettings

SETTINGS = GroqSettings(api_key="test-only-secret", model="requested-model")
MESSAGES = [{"role": "user", "content": "Synthetic connection test"}]


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    price: int


def envelope(content='{"price": 4999}', **changes):
    return {
        "model": "actual-response-model",
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"content": content},
            }
        ],
        **changes,
    }


def ask(handler, settings=SETTINGS):
    with GroqClient(settings, transport=httpx.MockTransport(handler)) as client:
        return client.complete_json(MESSAGES, Answer, name="test_answer")


def test_strict_output_and_actual_response_model():
    def handler(request):
        assert str(request.url) == "https://api.groq.com/openai/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer test-only-secret"
        body = json.loads(request.content)
        assert body["messages"] == MESSAGES
        assert body["model"] == "requested-model"
        assert body["response_format"]["json_schema"]["strict"] is True
        assert body["response_format"]["json_schema"]["schema"]["additionalProperties"] is False
        assert "tools" not in body
        return httpx.Response(200, json=envelope())

    result = ask(handler)
    assert result.value.price == 4999
    assert result.model == "actual-response-model"


@pytest.mark.parametrize(
    "content",
    [
        '{"price": "4999"}',
        '{"price": 4999.0}',
        '{"price": true}',
        '{"price": 4999, "extra": true}',
        "{}",
        "[]",
        "not json",
        None,
    ],
)
def test_malformed_or_wrongly_typed_output_is_not_success(content):
    with pytest.raises(ProviderUnavailable, match="invalid_response"):
        ask(lambda request: httpx.Response(200, json=envelope(content)))


@pytest.mark.parametrize("body", [{}, [], {"model": "m", "choices": []}, envelope(model=None)])
def test_invalid_provider_envelope_is_not_success(body):
    with pytest.raises(ProviderUnavailable, match="invalid_response"):
        ask(lambda request: httpx.Response(200, json=body))


def test_non_json_provider_body_is_not_success():
    with pytest.raises(ProviderUnavailable, match="invalid_response"):
        ask(lambda request: httpx.Response(200, text="<html>unavailable</html>"))


@pytest.mark.parametrize(
    "status,reason",
    [
        (400, "request_rejected"),
        (401, "authentication_failed"),
        (403, "authentication_failed"),
        (429, "rate_limited"),
        (503, "provider_error"),
        (307, "request_rejected"),
    ],
)
def test_errors_are_sanitized_and_never_retried(status, reason):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            status, text="test-only-secret", headers={"Location": "https://other.invalid"}
        )

    with pytest.raises(ProviderUnavailable) as caught:
        ask(handler)
    assert len(calls) == 1
    assert caught.value.reason == reason
    assert caught.value.status_code == status
    assert "test-only-secret" not in str(caught.value)


@pytest.mark.parametrize(
    "error,reason",
    [
        (httpx.ReadTimeout, "timeout"),
        (httpx.ConnectError, "connection_failed"),
    ],
)
def test_transport_failure_is_sanitized_without_retry(error, reason):
    calls = []

    def handler(request):
        calls.append(request)
        assert request.extensions["timeout"]["read"] < 20
        raise error("test-only-secret", request=request)

    with pytest.raises(ProviderUnavailable) as caught:
        ask(handler)
    assert caught.value.reason == reason
    assert "test-only-secret" not in str(caught.value)
    assert len(calls) == 1


def test_missing_key_never_attempts_network():
    def handler(request):
        pytest.fail("Missing key must not call the network")

    with pytest.raises(ProviderUnavailable, match="not_configured"):
        ask(handler, GroqSettings())


@pytest.mark.parametrize("finish", ["length", "tool_calls", None])
def test_incomplete_or_tool_response_cannot_be_accepted(finish):
    body = envelope()
    body["choices"][0]["finish_reason"] = finish
    with pytest.raises(ProviderUnavailable, match="incomplete_response"):
        ask(lambda request: httpx.Response(200, json=body))


def test_explicit_refusal_cannot_be_a_valid_answer():
    body = envelope()
    body["choices"][0]["message"]["refusal"] = "refused"
    with pytest.raises(ProviderUnavailable, match="refused"):
        ask(lambda request: httpx.Response(200, json=body))


@pytest.mark.parametrize("timeout", [0, -1, 20, float("inf"), float("nan")])
def test_timeout_configuration_stays_below_core_timeout(timeout):
    with pytest.raises(ValueError, match="GROQ_TIMEOUT_SECONDS"):
        GroqSettings(timeout_seconds=timeout)


def test_environment_loading_keeps_secret_out_of_repr(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-only-secret")
    monkeypatch.setenv("GROQ_MODEL", "test-model")
    monkeypatch.setenv("GROQ_TIMEOUT_SECONDS", "8")
    settings = GroqSettings.from_env()
    assert settings.configured and settings.model == "test-model"
    assert settings.timeout_seconds == 8
    assert "test-only-secret" not in repr(settings)


def test_cli_failure_prints_safe_reason_only(monkeypatch, capsys):
    monkeypatch.setenv("GROQ_API_KEY", "test-only-secret")
    monkeypatch.setenv("GROQ_TIMEOUT_SECONDS", "12")
    transport = httpx.MockTransport(lambda request: httpx.Response(401, text="test-only-secret"))
    monkeypatch.setattr(
        check_provider, "GroqClient", lambda settings: GroqClient(settings, transport=transport)
    )
    assert check_provider.main() == 1
    output = capsys.readouterr()
    assert "authentication_failed (HTTP 401)" in output.err
    assert "test-only-secret" not in output.err + output.out


def test_cli_success_requires_valid_json_and_prints_actual_model(monkeypatch, capsys):
    monkeypatch.setenv("GROQ_API_KEY", "test-only-secret")
    monkeypatch.setenv("GROQ_TIMEOUT_SECONDS", "12")
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json=envelope('{"connected": true}'))
    )
    monkeypatch.setattr(
        check_provider, "GroqClient", lambda settings: GroqClient(settings, transport=transport)
    )
    assert check_provider.main() == 0
    assert "actual-response-model" in capsys.readouterr().out
