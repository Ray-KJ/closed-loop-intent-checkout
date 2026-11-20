"""Groq structured completions with bounded 429 and invalid-JSON retries; no body logging.

The caller supplies a Pydantic output model; JSON Schema constrains generation and
strict local validation checks the result again. The actual response model is kept
separately from model-generated text so judge rows can record the model that answered.
"""

import logging
import math
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from types import TracebackType
from typing import Generic, Self, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from llm_service.settings import GroqSettings

Result = TypeVar("Result", bound=BaseModel)
logger = logging.getLogger(__name__)
MAX_RATE_LIMIT_RETRIES = 2
# Groq rejects output that breaks the JSON schema with 400 json_validate_failed. It is
# random per request (about 1 in 4 judge calls in eval/judge), so one retry is worthwhile.
MAX_INVALID_JSON_RETRIES = 1
MIN_RETRY_WINDOW_SECONDS = 1.0
CONNECT_TIMEOUT_SECONDS = 10.0


def retry_after_seconds(value: str | None) -> float | None:
    """Accept seconds (including Groq's fractional delays) or an HTTP date."""
    if value is None:
        return None
    try:
        delay = float(value)
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                return None
            delay = max(0.0, (date - datetime.now(UTC)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return None
    return delay if math.isfinite(delay) and delay >= 0 else None


def rate_limit_reason(response: httpx.Response) -> str:
    """Classify non-transient 429s without exposing or logging provider text."""
    try:
        error = response.json().get("error", {})
        code = error.get("code")
        message = str(error.get("message", "")).casefold()
    except (ValueError, AttributeError, TypeError):
        return "rate_limited"
    if "request too large" in message:
        return "request_too_large"
    if code in ("insufficient_quota", "quota_exceeded") or any(
        phrase in message for phrase in ("tokens per day", "requests per day")
    ):
        return "quota_exhausted"
    return "rate_limited"


def is_invalid_generation(response: httpx.Response) -> bool:
    """Groq's 400 for model output that failed its JSON schema; reads only the error code."""
    if response.status_code != 400:
        return False
    try:
        return response.json().get("error", {}).get("code") == "json_validate_failed"
    except (ValueError, AttributeError, TypeError):
        return False


class ProviderUnavailable(Exception):
    """A safe reason, never a raw provider response, prompt or credential."""

    def __init__(self, reason: str, status_code: int | None = None, *, stage: str | None = None):
        super().__init__(reason)
        self.reason = reason
        self.status_code = status_code
        # Internal code labels only; never provider text, prompts or credentials.
        self.stage = stage


@dataclass(frozen=True)
class Completion(Generic[Result]):
    value: Result
    model: str


class GroqClient:
    def __init__(self, settings: GroqSettings, *, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self._deadline: float | None = None
        self.longest_retry_after: float | None = None
        self._http = httpx.Client(
            base_url="https://api.groq.com/openai/v1/",
            headers={"Authorization": f"Bearer {settings.api_key}"},
            timeout=httpx.Timeout(
                settings.timeout_seconds,
                connect=min(CONNECT_TIMEOUT_SECONDS, settings.timeout_seconds),
            ),
            follow_redirects=False,
            transport=transport,
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._http.close()

    def complete_json(
        self,
        messages: list[dict[str, str]],
        output: type[Result],
        *,
        name: str,
        max_tokens: int = 1024,
    ) -> Completion[Result]:
        for attempt in range(MAX_INVALID_JSON_RETRIES + 1):
            try:
                return self._complete_once(messages, output, name=name, max_tokens=max_tokens)
            except ProviderUnavailable as error:
                retry = error.reason == "invalid_generation" and attempt < MAX_INVALID_JSON_RETRIES
                if not retry:
                    raise
                # Code label only; the rejected generation is never logged.
                logger.warning("Groq rejected generated JSON: attempt=%s retry=True", attempt + 1)
        raise AssertionError("unreachable")

    def _complete_once(
        self,
        messages: list[dict[str, str]],
        output: type[Result],
        *,
        name: str,
        max_tokens: int,
    ) -> Completion[Result]:
        if not self.settings.configured:
            raise ProviderUnavailable("not_configured")
        if self._deadline is None:
            self._deadline = time.monotonic() + self.settings.call_budget_seconds
        for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
            remaining = self._deadline - time.monotonic()
            if remaining <= 0:
                raise ProviderUnavailable("timeout")
            network_timeout = min(self.settings.timeout_seconds, remaining)
            try:
                response = self._http.post(
                    "chat/completions",
                    json={
                        "model": self.settings.model,
                        "messages": messages,
                        "temperature": 0,
                        "max_completion_tokens": max_tokens,
                        "response_format": {
                            "type": "json_schema",
                            "json_schema": {
                                "name": name,
                                "strict": True,
                                "schema": output.model_json_schema(),
                            },
                        },
                    },
                    timeout=httpx.Timeout(
                        network_timeout, connect=min(CONNECT_TIMEOUT_SECONDS, network_timeout)
                    ),
                )
            except httpx.TimeoutException:
                raise ProviderUnavailable("timeout") from None
            except httpx.HTTPError:
                raise ProviderUnavailable("connection_failed") from None
            if response.status_code != 429:
                if time.monotonic() >= self._deadline:
                    raise ProviderUnavailable("timeout")
                break
            raw_delay = response.headers.get("retry-after")
            delay = retry_after_seconds(raw_delay)
            reason = rate_limit_reason(response)
            if delay is not None:
                self.longest_retry_after = max(self.longest_retry_after or 0, delay)
            # Some real 429s have no Retry-After. Use a short bounded backoff,
            # not a fabricated server wait. Invalid PRESENT headers still fail.
            wait = delay if raw_delay is not None else float(2**attempt)
            remaining = self._deadline - time.monotonic()
            # A quick response may fit even without a full configured timeout left.
            # Keep the WHOLE server wait, reserve a useful attempt window, then let
            # the next iteration clamp its network timeout to the actual remainder.
            minimum_attempt = min(MIN_RETRY_WINDOW_SECONDS, self.settings.timeout_seconds)
            retry = (
                reason == "rate_limited"
                and wait is not None
                and attempt < MAX_RATE_LIMIT_RETRIES
                and wait + minimum_attempt < remaining
            )
            # Numeric timing only. Never log headers, bodies, prompts or credentials.
            logger.warning(
                "Groq rate limited: retry_after_seconds=%s attempt=%s retry=%s "
                "remaining_budget_seconds=%.3f",
                delay,
                attempt + 1,
                retry,
                max(0, remaining),
            )
            response.close()
            if not retry:
                raise ProviderUnavailable(reason, 429)
            logger.info(
                "Groq retry scheduled: wait_seconds=%s source=%s",
                wait,
                "retry_after" if raw_delay is not None else "bounded_backoff",
            )
            time.sleep(wait)
        if not response.is_success:
            reason = "provider_error"
            if response.status_code in (401, 403):
                reason = "authentication_failed"
            elif response.status_code == 429:
                reason = "rate_limited"
            elif is_invalid_generation(response):
                reason = "invalid_generation"
            elif response.status_code < 500:
                reason = "request_rejected"
            raise ProviderUnavailable(reason, response.status_code)
        try:
            body = response.json()
            choice = body["choices"][0]
            model = body["model"]
            if choice.get("finish_reason") != "stop":
                raise ProviderUnavailable("incomplete_response")
            if choice["message"].get("refusal"):
                raise ProviderUnavailable("refused")
            content = choice["message"]["content"]
            if not isinstance(content, str) or not isinstance(model, str) or not model.strip():
                raise ProviderUnavailable("invalid_response", stage="provider_envelope")
            value = output.model_validate_json(content, strict=True)
        except ValidationError:
            raise ProviderUnavailable("invalid_response", stage="provider_schema") from None
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise ProviderUnavailable("invalid_response", stage="provider_envelope") from None
        return Completion(value=value, model=model)
