"""Use a fake HTTP transport: no credentials, paid calls or internet needed."""

import json
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from types import SimpleNamespace

import httpx
import pytest
from pydantic import BaseModel, ConfigDict

from llm_service import check_provider, provider
from llm_service.provider import GroqClient, ProviderUnavailable, retry_after_seconds
from llm_service.settings import GroqSettings

# Keep explicit short-budget regressions alongside the new 45 s production default.
SETTINGS = GroqSettings(api_key="test-only-secret", model="requested-model", call_budget_seconds=18)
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


@pytest.mark.parametrize(
    "body,stage",
    [(envelope('{"price":"PRIVATE_PATTERN"}'), "provider_schema"), ({}, "provider_envelope")],
)
def test_invalid_response_diagnostics_identify_the_stage_without_exposing_model_output(body, stage):
    with pytest.raises(ProviderUnavailable) as caught:
        ask(lambda request: httpx.Response(200, json=body))
    assert caught.value.reason == "invalid_response" and caught.value.stage == stage
    assert "PRIVATE_PATTERN" not in str(caught.value)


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
            status,
            text="test-only-secret",
            headers={"Location": "https://other.invalid", "Retry-After": "not-a-duration"},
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
        (httpx.ConnectTimeout, "timeout"),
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


@pytest.mark.parametrize(
    "operation_timeout,budget,expected_connect",
    [(12, 45, 10), (8, 45, 8), (12, 5, 5)],
)
def test_connect_timeout_allows_slower_networks_but_respects_other_limits(
    monkeypatch, operation_timeout, budget, expected_connect
):
    fake_clock(monkeypatch)
    settings = GroqSettings(
        api_key="test-only-secret",
        timeout_seconds=operation_timeout,
        call_budget_seconds=budget,
    )

    def handler(request):
        assert request.extensions["timeout"]["connect"] == expected_connect
        assert request.extensions["timeout"]["read"] == min(operation_timeout, budget)
        return httpx.Response(200, json=envelope())

    assert ask(handler, settings).value.price == 4999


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
def test_operation_timeout_configuration_remains_bounded(timeout):
    with pytest.raises(ValueError, match="GROQ_TIMEOUT_SECONDS"):
        GroqSettings(timeout_seconds=timeout)


def test_default_budget_matches_the_coordinated_core_profile(monkeypatch):
    monkeypatch.delenv("GROQ_CALL_BUDGET_SECONDS", raising=False)
    assert GroqSettings().call_budget_seconds == 45
    assert GroqSettings.from_env().call_budget_seconds == 45


def test_explicit_short_budget_remains_supported(monkeypatch):
    monkeypatch.setenv("GROQ_CALL_BUDGET_SECONDS", "18")
    assert GroqSettings.from_env().call_budget_seconds == 18


def test_environment_loading_keeps_secret_out_of_repr(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-only-secret")
    monkeypatch.setenv("GROQ_MODEL", "test-model")
    monkeypatch.setenv("GROQ_TIMEOUT_SECONDS", "8")
    monkeypatch.setenv("GROQ_CALL_BUDGET_SECONDS", "45")
    settings = GroqSettings.from_env()
    assert settings.configured and settings.model == "test-model"
    assert settings.timeout_seconds == 8
    assert settings.call_budget_seconds == 45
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


def fake_clock(monkeypatch):
    state = SimpleNamespace(now=0.0, sleeps=[])

    def sleep(delay):
        state.sleeps.append(delay)
        state.now += delay

    monkeypatch.setattr(provider, "time", SimpleNamespace(monotonic=lambda: state.now, sleep=sleep))
    return state


@pytest.mark.parametrize("value", [None, "", "bad", "-1", "NaN", "Infinity"])
def test_unusable_retry_after_is_not_a_reason_to_guess_or_wait(value):
    assert retry_after_seconds(value) is None


def test_retry_after_seconds_and_http_date():
    assert retry_after_seconds("0") == 0
    assert retry_after_seconds("1.25") == 1.25
    future = format_datetime(datetime.now(UTC) + timedelta(seconds=10), usegmt=True)
    assert 8 <= retry_after_seconds(future) <= 10


def test_429_retries_the_same_completion_after_the_server_delay(monkeypatch, caplog):
    clock = fake_clock(monkeypatch)
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        clock.now += 0.2
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "2"}, text="secret body")
        return httpx.Response(200, json=envelope())

    assert ask(handler).value.price == 4999
    assert calls[0] == calls[1]
    assert clock.sleeps == [2]
    assert "retry_after_seconds=2.0" in caplog.text
    assert "secret body" not in caplog.text and "test-only-secret" not in caplog.text


def test_429_has_at_most_two_retries_even_for_zero_delay(monkeypatch):
    clock = fake_clock(monkeypatch)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429, headers={"Retry-After": "0"})

    with pytest.raises(ProviderUnavailable, match="rate_limited"):
        ask(handler)
    assert len(calls) == 3 and clock.sleeps == [0, 0]


@pytest.mark.parametrize("delay,elapsed", [(17, 0), (16, 1), (24, 0), (60, 0), (0, 17.5)])
def test_retry_never_waits_without_room_for_a_useful_attempt(monkeypatch, delay, elapsed):
    clock = fake_clock(monkeypatch)
    calls = []

    def handler(request):
        calls.append(request)
        clock.now += elapsed
        return httpx.Response(429, headers={"Retry-After": str(delay)})

    with pytest.raises(ProviderUnavailable, match="rate_limited"):
        ask(handler)
    assert len(calls) == 1 and not clock.sleeps


@pytest.mark.parametrize("delay,elapsed", [(9, 0.2), (16, 0.2), (2, 5)])
def test_retry_uses_the_remaining_window_instead_of_reserving_a_full_timeout(
    monkeypatch, delay, elapsed
):
    clock = fake_clock(monkeypatch)
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            clock.now += elapsed
            return httpx.Response(429, headers={"Retry-After": str(delay)})
        remaining = SETTINGS.call_budget_seconds - elapsed - delay
        assert request.extensions["timeout"]["read"] == remaining
        assert request.extensions["timeout"]["connect"] == min(10, remaining)
        clock.now += 0.2
        return httpx.Response(200, json=envelope())

    assert ask(handler).value.price == 4999
    assert len(calls) == 2 and clock.sleeps == [delay]
    assert clock.now < SETTINGS.call_budget_seconds


def test_retries_share_one_deadline_and_shrink_each_attempt(monkeypatch):
    clock = fake_clock(monkeypatch)
    timeouts = []

    def handler(request):
        timeouts.append(request.extensions["timeout"]["read"])
        if len(timeouts) < 3:
            return httpx.Response(429, headers={"Retry-After": str(9 if len(timeouts) == 1 else 5)})
        return httpx.Response(200, json=envelope())

    assert ask(handler).value.price == 4999
    assert timeouts == [12, 9, 4] and clock.sleeps == [9, 5]


def test_no_new_attempt_is_sent_if_sleep_overshoots_the_deadline(monkeypatch):
    clock = fake_clock(monkeypatch)
    calls = []

    def oversleep(delay):
        clock.sleeps.append(delay)
        clock.now += delay + 3

    monkeypatch.setattr(provider.time, "sleep", oversleep)

    def handler(request):
        calls.append(request)
        return httpx.Response(429, headers={"Retry-After": "16"})

    with pytest.raises(ProviderUnavailable, match="timeout"):
        ask(handler)
    assert len(calls) == 1 and clock.sleeps == [16]


def test_a_response_arriving_after_budget_is_not_returned_as_success(monkeypatch):
    clock = fake_clock(monkeypatch)

    def handler(request):
        clock.now = 19
        return httpx.Response(200, json=envelope())

    with pytest.raises(ProviderUnavailable, match="timeout"):
        ask(handler)


def test_reply_repair_and_retries_share_the_original_budget(monkeypatch):
    clock = fake_clock(monkeypatch)
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            clock.now = 15
            return httpx.Response(200, json=envelope())
        if len(calls) == 2:
            assert request.extensions["timeout"]["read"] == 3
            return httpx.Response(429, headers={"Retry-After": "1"})
        assert request.extensions["timeout"]["read"] == 2
        return httpx.Response(429, headers={"Retry-After": "2"})

    with GroqClient(SETTINGS, transport=httpx.MockTransport(handler)) as client:
        client.complete_json(MESSAGES, Answer, name="initial")
        with pytest.raises(ProviderUnavailable, match="rate_limited"):
            client.complete_json(MESSAGES, Answer, name="reply_repair")
        assert client.longest_retry_after == 2
    assert len(calls) == 3 and clock.sleeps == [1]


def test_missing_retry_after_uses_bounded_backoff_without_inventing_a_server_wait(monkeypatch):
    clock = fake_clock(monkeypatch)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429) if len(calls) < 3 else httpx.Response(200, json=envelope())

    with GroqClient(SETTINGS, transport=httpx.MockTransport(handler)) as client:
        assert client.complete_json(MESSAGES, Answer, name="missing_header").value.price == 4999
        assert client.longest_retry_after is None
    assert len(calls) == 3 and clock.sleeps == [1, 2]


@pytest.mark.parametrize(
    "body,reason",
    [
        (
            {"error": {"code": "rate_limit_exceeded", "message": "Request too large for TPM"}},
            "request_too_large",
        ),
        ({"error": {"code": "insufficient_quota"}}, "quota_exhausted"),
        ({"error": {"message": "Rate limit reached on tokens per day"}}, "quota_exhausted"),
        ({"error": {"message": "Rate limit reached on requests per day"}}, "quota_exhausted"),
    ],
)
def test_non_transient_429s_are_not_retried_even_if_a_wait_header_is_present(
    monkeypatch, body, reason
):
    clock = fake_clock(monkeypatch)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429, json=body, headers={"Retry-After": "1"})

    with pytest.raises(ProviderUnavailable, match=reason):
        ask(handler)
    assert len(calls) == 1 and not clock.sleeps


@pytest.mark.parametrize("budget", [0, -1, 61, float("inf"), float("nan")])
def test_invalid_total_call_budgets_are_refused(budget):
    with pytest.raises(ValueError, match="GROQ_CALL_BUDGET_SECONDS"):
        GroqSettings(call_budget_seconds=budget)


@pytest.mark.parametrize("delay", [24, 31, 35])
def test_observed_long_delays_fit_a_coordinated_larger_budget(monkeypatch, delay):
    clock = fake_clock(monkeypatch)
    calls = []

    def handler(request):
        calls.append(request)
        clock.now += 0.2
        return (
            httpx.Response(429, headers={"Retry-After": str(delay)})
            if len(calls) == 1
            else (httpx.Response(200, json=envelope()))
        )

    assert ask(
        handler, GroqSettings(api_key="test-only-secret", call_budget_seconds=45)
    ).value.price
    assert len(calls) == 2 and clock.sleeps == [delay]


def invalid_json_400():
    return httpx.Response(
        400,
        json={
            "error": {
                "code": "json_validate_failed",
                "message": "Failed to generate JSON.",
                "failed_generation": "{results test-only-secret",
            }
        },
    )


def test_invalid_generation_is_retried_once_with_the_same_request(caplog):
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        return invalid_json_400() if len(calls) == 1 else httpx.Response(200, json=envelope())

    assert ask(handler).value.price == 4999
    assert len(calls) == 2 and calls[0] == calls[1]
    assert "Groq rejected generated JSON: attempt=1 retry=True" in caplog.text
    assert "test-only-secret" not in caplog.text


def test_repeated_invalid_generation_stops_after_one_retry():
    calls = []

    def handler(request):
        calls.append(request)
        return invalid_json_400()

    with pytest.raises(ProviderUnavailable) as caught:
        ask(handler)
    assert len(calls) == 2
    assert caught.value.reason == "invalid_generation"
    assert caught.value.status_code == 400
    assert "test-only-secret" not in str(caught.value)


def test_invalid_generation_retry_shares_the_original_budget(monkeypatch):
    clock = fake_clock(monkeypatch)
    calls = []

    def handler(request):
        calls.append(request)
        clock.now += SETTINGS.call_budget_seconds - 1 if len(calls) == 1 else 5
        return invalid_json_400() if len(calls) == 1 else httpx.Response(200, json=envelope())

    with pytest.raises(ProviderUnavailable, match="timeout"):
        ask(handler)
    assert len(calls) == 2


@pytest.mark.parametrize(
    "body", [{"error": {"code": "invalid_request_error"}}, {"error": "x"}, "not json"]
)
def test_other_400s_are_not_retried(body):
    calls = []

    def handler(request):
        calls.append(request)
        if isinstance(body, str):
            return httpx.Response(400, text=body)
        return httpx.Response(400, json=body)

    with pytest.raises(ProviderUnavailable, match="request_rejected"):
        ask(handler)
    assert len(calls) == 1
