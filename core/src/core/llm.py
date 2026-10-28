"""The Core -> LLM service client: `/parse` and `/judge` (D5, D6, contracts §5 "Core <-> LLM
service").

Calls go one way, Core to the LLM service, which holds no data. Any failure of the call is
LLMUnavailable, which the routes answer with a contained 503 `llm_unavailable`: an error
from httpx (timeouts and refused connections included), a non-2xx status, a body that is
not JSON, or JSON that does not fit ParseResult (or, for `/judge`, a list of JudgeRow).
`collect` is `/parse` in collect mode: it sends the chat's draft with Core's catalog options
and fails in the same four ways, the last being JSON that does not fit CollectionResult.
Never retries. Each JudgeRow names the `model` that judged it, and a row without one is a
shape failure (Q4).

The result models check types only: no vocabulary, count or minimum rules, which are the
mandate's (mandates.py). They are strict, so a float or a string where an int belongs is
a shape failure, and they ignore extra keys, which are dropped.

Lines marked `# rule:` are each guarded by a deletion test.
"""

from typing import Literal

import httpx
from fastapi import Request
from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

_RESULT_CONFIG = ConfigDict(extra="ignore", strict=True)

CollectStatus = Literal["ready", "needs_input", "out_of_scope", "confirm_switch"]


class ParsedSoft(BaseModel):
    model_config = _RESULT_CONFIG

    id: str
    text: str


class ParsedHard(BaseModel):
    model_config = _RESULT_CONFIG

    category: str | None
    color: list[str] | None
    size: str | None
    max_price: int | None
    qty: int


class ParsedSlot(BaseModel):
    model_config = _RESULT_CONFIG

    id: str
    hard: ParsedHard
    soft: list[ParsedSoft]


class ParseResult(BaseModel):
    model_config = _RESULT_CONFIG

    slots: list[ParsedSlot]
    max_total: int | None
    reply: str | None = None


class ChatHard(BaseModel):
    """Extra keys are refused, so a `size_allowlist` is a shape failure, never dropped (C35)."""

    model_config = ConfigDict(extra="forbid", strict=True)  # rule: chat_result_hard_forbids_extra

    category: str | None
    color: list[str] | None
    size: str | None
    max_price: int | None
    qty: int | None  # rule: chat_result_qty_nullable


class ChatSlot(BaseModel):
    model_config = _RESULT_CONFIG

    id: str
    hard: ChatHard
    soft: list[ParsedSoft]


class ChatDraft(BaseModel):
    model_config = _RESULT_CONFIG

    slots: list[ChatSlot]
    max_total: int | None


class CollectionResult(BaseModel):
    model_config = _RESULT_CONFIG

    draft: ChatDraft
    status: CollectStatus  # rule: collect_status_vocab
    confirmed_fields: list[str]
    missing_fields: list[str]
    reply: str


class JudgeRow(BaseModel):
    model_config = _RESULT_CONFIG

    constraint_id: str
    result: Literal["pass", "fail", "exception"]
    quote: str | None
    source_field: str | None
    model: str


_JUDGE_ROWS = TypeAdapter(list[JudgeRow])


class LLMUnavailable(Exception):
    """The LLM service could not give a usable answer."""


def parse(client: httpx.Client, raw_request: str, current: dict | None) -> ParseResult:
    """POST /parse with `{raw_request}`, or `{raw_request, current}` when editing a draft."""
    body: dict = {"raw_request": raw_request}
    if current is not None:
        body["current"] = current
    try:
        response = client.post("/parse", json=body)
    except httpx.HTTPError as e:
        raise LLMUnavailable(f"/parse failed: {e!r}") from e
    if not response.is_success:  # rule: llm_error_status
        raise LLMUnavailable(f"/parse answered {response.status_code}")
    try:
        data = response.json()
    except ValueError as e:
        raise LLMUnavailable("/parse answered a body that is not JSON") from e
    try:
        return ParseResult.model_validate(data)
    except ValidationError as e:
        raise LLMUnavailable("/parse answered a body that does not fit ParseResult") from e


def collect(client: httpx.Client, request: dict, options: dict) -> CollectionResult:
    """POST /parse in collect mode: the chat's request plus Core's catalog options."""
    body = {
        "mode": "collect",  # rule: collect_mode
        **request,
        "catalog_options": options,  # rule: sends_options
    }
    try:
        response = client.post("/parse", json=body)
    except httpx.HTTPError as e:
        raise LLMUnavailable(f"/parse (collect) failed: {e!r}") from e
    if not response.is_success:  # rule: collect_error_status
        raise LLMUnavailable(f"/parse (collect) answered {response.status_code}")
    try:
        data = response.json()
    except ValueError as e:
        raise LLMUnavailable("/parse (collect) answered a body that is not JSON") from e
    try:
        return CollectionResult.model_validate(data)
    except ValidationError as e:
        raise LLMUnavailable("/parse (collect) answered a wrong-shaped body") from e


def judge(client: httpx.Client, soft: list[dict], product: dict) -> list[JudgeRow]:
    """POST /judge with `{soft, product}`: the judge's rows for one cart item."""
    try:
        response = client.post("/judge", json={"soft": soft, "product": product})
    except httpx.HTTPError as e:
        raise LLMUnavailable(f"/judge failed: {e!r}") from e
    if not response.is_success:  # rule: judge_error_status
        raise LLMUnavailable(f"/judge answered {response.status_code}")
    try:
        data = response.json()
    except ValueError as e:
        raise LLMUnavailable("/judge answered a body that is not JSON") from e
    try:
        return _JUDGE_ROWS.validate_python(data)
    except ValidationError as e:
        raise LLMUnavailable("/judge answered a body that is not a list of JudgeRow") from e


def client(request: Request) -> httpx.Client:
    """FastAPI dependency: the LLM service client the app opened in its lifespan."""
    return request.app.state.llm
