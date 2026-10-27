"""Groq structured completions. No tools, DB access, retries or provider-body logging.

The caller supplies a Pydantic output model; JSON Schema constrains generation and
strict local validation checks the result again. The actual response model is kept
separately from model-generated text so judge rows can record the model that answered.
"""

from dataclasses import dataclass
from types import TracebackType
from typing import Generic, Self, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from llm_service.settings import GroqSettings

Result = TypeVar("Result", bound=BaseModel)


class ProviderUnavailable(Exception):
    """A safe reason, never a raw provider response, prompt or credential."""

    def __init__(self, reason: str, status_code: int | None = None):
        super().__init__(reason)
        self.reason = reason
        self.status_code = status_code


@dataclass(frozen=True)
class Completion(Generic[Result]):
    value: Result
    model: str


class GroqClient:
    def __init__(self, settings: GroqSettings, *, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self._http = httpx.Client(
            base_url="https://api.groq.com/openai/v1/",
            headers={"Authorization": f"Bearer {settings.api_key}"},
            timeout=httpx.Timeout(settings.timeout_seconds, connect=3),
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
        if not self.settings.configured:
            raise ProviderUnavailable("not_configured")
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
            )
        except httpx.TimeoutException:
            raise ProviderUnavailable("timeout") from None
        except httpx.HTTPError:
            raise ProviderUnavailable("connection_failed") from None
        if not response.is_success:
            reason = "provider_error"
            if response.status_code in (401, 403):
                reason = "authentication_failed"
            elif response.status_code == 429:
                reason = "rate_limited"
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
                raise ProviderUnavailable("invalid_response")
            value = output.model_validate_json(content, strict=True)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, ValidationError):
            raise ProviderUnavailable("invalid_response") from None
        return Completion(value=value, model=model)
