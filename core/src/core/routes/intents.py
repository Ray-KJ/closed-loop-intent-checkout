"""The mandate routes: create, parse, edit, register, sign, list and read (contracts §5).

The user is always the caller (`X-Demo-User`); a body `user_id` is a validation 422.
Every `/intents/{id}` route answers only for the caller's mandate, and another user's is a
404 like a missing one (D37). Refusals use Core's error body (core.users); a body the
client sent that fails validation is FastAPI's validation 422.

POST /intents builds the mandate from the LLM's parse, which is untrusted model output: a
parse that breaks a mandate rule is Core's refusal, never FastAPI's validation list, whose
`loc` would point at fields the client never sent (C20). A colour or size outside the
catalog is `unknown_value`; any other broken rule is `parse_invalid`, naming the first
error's path and value. POST /intents/parse relays the LLM's parse and stores nothing.

Lines marked `# rule:` are each guarded by a deletion test.
"""

from datetime import datetime
from typing import Annotated, Literal, NotRequired, TypedDict

import httpx
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from psycopg import Connection
from pydantic import BaseModel, ConfigDict, ValidationError

from core import intents, llm, passkeys
from core.db import get_conn
from core.lifecycle import TransitionRejected
from core.mandates import (
    MandateNotFound,
    MandateRejected,
    Reason,
    UnknownValue,
    check_vocabulary,
    create_mandate,
    edit_draft,
    register_mandate,
    sign_mandate,
)
from core.users import caller, now, refusal, refusals, validation_422

router = APIRouter()

Caller = Annotated[str, Depends(caller)]
Conn = Annotated[Connection, Depends(get_conn)]
Now = Annotated[datetime, Depends(now)]
LLMClient = Annotated[httpx.Client, Depends(llm.client)]

# /register and GET /intents/{id} carry request options. Their models document the shape in
# OpenAPI, but the routes return a JSONResponse, so FastAPI does not re-validate it: the
# omitted-transports rule in passkeys.request_options is the one guard of that key.

# Request bodies refuse unknown keys at every level and never coerce a value.
_BODY_CONFIG = ConfigDict(extra="forbid", strict=True)


class CreateIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")  # rule: intent_body_forbids_extra

    raw_request: str
    mode: Literal["autonomous", "confirm"]


class SoftIn(BaseModel):
    model_config = _BODY_CONFIG

    id: str
    text: str


class HardIn(BaseModel):
    """Types only: the vocabulary and minimums are checked after, as Core's refusals."""

    model_config = _BODY_CONFIG

    category: str | None
    color: list[str] | None
    size: str | None
    max_price: int | None
    qty: int


class SlotIn(BaseModel):
    model_config = _BODY_CONFIG

    id: str
    hard: HardIn
    soft: list[SoftIn]


class ParseCurrent(BaseModel):
    model_config = _BODY_CONFIG

    slots: list[SlotIn]
    max_total: int | None


class ParseRequest(BaseModel):
    model_config = _BODY_CONFIG

    raw_request: str
    current: ParseCurrent | None = None


class IntentEdit(BaseModel):
    """A key left out is unchanged; `null` is passed through to the mandate's own rules."""

    model_config = _BODY_CONFIG

    slots: list[SlotIn] | None = None
    max_total: int | None = None
    seller_allowlist: list[str] | None = None
    expires_at: str | None = None


class Assertion(BaseModel):
    model_config = _BODY_CONFIG

    credential_id: str
    authenticator_data: str
    client_data_json: str
    signature: str


class SoftOut(TypedDict):
    id: str
    text: str


class HardOut(TypedDict):
    category: str | None
    color: list[str] | None
    size: str | None
    max_price: int | None
    qty: int


class SlotOut(TypedDict):
    id: str
    hard: HardOut
    soft: list[SoftOut]


class SignatureOut(TypedDict):
    credential_id: str
    authenticator_data: str
    client_data_json: str
    signature: str


class MandateView(TypedDict):
    intent_id: str
    user_id: str
    raw_request: str
    mode: str
    slots: list[SlotOut]
    max_total: int | None
    seller_allowlist: list[str] | None
    expires_at: str
    status: str
    signature: SignatureOut | None
    checkout_hash: str | None
    created_at: str
    expired: bool
    watching: bool


class AllowCredential(TypedDict):
    type: str
    id: str
    transports: NotRequired[list[str]]


class RequestOptions(TypedDict):
    challenge: str
    rpId: str
    allowCredentials: list[AllowCredential]
    userVerification: str
    timeout: int


LogEntry = TypedDict(
    "LogEntry",
    {
        "intent_id": str,
        "from": str | None,
        "to": str,
        "actor": str,
        "reason": str,
        "at": str,
    },
)


class IntentDetail(TypedDict):
    mandate: MandateView
    latest_cart: dict | None
    verdict: dict | None
    log: list[LogEntry]
    latest_run: dict | None
    run_events: list[dict]
    order_id: str | None
    signing_options: RequestOptions | None
    cart_approval_options: RequestOptions | None


class ParseOut(TypedDict):
    slots: list[SlotOut]
    max_total: int | None
    reply: str | None


def _path(loc: tuple) -> str:
    """A pydantic `loc` as a path: keys joined by dots, list positions in brackets."""
    path = ""
    for part in loc:
        path += f"[{part}]" if isinstance(part, int) else (f".{part}" if path else str(part))
    return path


def _not_found(e: MandateNotFound) -> Exception:
    return refusal(404, "not_found")


@router.post("/intents", status_code=201, response_model=MandateView)
def create_intent(
    body: CreateIntent, user_id: Caller, conn: Conn, client: LLMClient, moment: Now
) -> dict:
    try:
        parsed = llm.parse(client, body.raw_request, None)
    except llm.LLMUnavailable as e:
        raise refusal(503, "llm_unavailable") from e
    slots = [slot.model_dump() for slot in parsed.slots]
    try:
        check_vocabulary(conn, slots)
    except UnknownValue as e:
        raise refusal(422, "unknown_value", field=e.field, allowed=e.allowed) from e
    try:
        intent_id = create_mandate(
            conn,
            user_id=user_id,
            raw_request=body.raw_request,
            mode=body.mode,
            slots=slots,
            max_total=parsed.max_total,
            seller_allowlist=None,
            now=moment,
        )
    except ValidationError as e:
        first = e.errors(include_url=False)[0]
        raise refusal(422, "parse_invalid", field=_path(first["loc"]), value=first["input"]) from e
    return intents.mandate_view(conn, intents.own_row(conn, intent_id, user_id), now=moment)


@router.post("/intents/parse", response_model=ParseOut)
def parse_intent(body: ParseRequest, user_id: Caller, client: LLMClient) -> dict:
    current = body.current.model_dump() if body.current is not None else None
    try:
        return llm.parse(client, body.raw_request, current).model_dump()
    except llm.LLMUnavailable as e:
        raise refusal(503, "llm_unavailable") from e


@router.patch("/intents/{intent_id}", response_model=MandateView)
def edit_intent(
    intent_id: str, body: IntentEdit, user_id: Caller, conn: Conn, moment: Now
) -> dict:
    changes = body.model_dump(exclude_unset=True)
    if changes.get("slots") is not None:
        try:
            check_vocabulary(conn, changes["slots"])
        except UnknownValue as e:
            raise refusal(422, "unknown_value", field=e.field, allowed=e.allowed) from e
    try:
        edit_draft(conn, intent_id, user_id=user_id, changes=changes, now=moment)
    except ValidationError as e:
        raise validation_422(e) from e
    except MandateNotFound as e:
        raise _not_found(e) from e
    except MandateRejected as e:
        if Reason.NOT_DRAFT in e.reasons:  # rule: patch_not_draft_is_409
            raise refusal(409, Reason.NOT_DRAFT.value) from e
        raise refusals(422, [reason.value for reason in e.reasons]) from e
    except TransitionRejected as e:
        raise refusal(409, e.reason.value) from e
    return intents.mandate_view(conn, intents.own_row(conn, intent_id, user_id), now=moment)


@router.post("/intents/{intent_id}/register", response_model=RequestOptions)
def register_intent(intent_id: str, user_id: Caller, conn: Conn, moment: Now) -> JSONResponse:
    try:
        challenge = register_mandate(conn, intent_id, user_id=user_id, now=moment)
    except MandateNotFound as e:
        raise _not_found(e) from e
    except MandateRejected as e:
        raise refusals(422, [reason.value for reason in e.reasons]) from e
    except TransitionRejected as e:
        raise refusal(409, e.reason.value) from e
    return JSONResponse(passkeys.request_options(conn, user_id, challenge))


@router.post("/intents/{intent_id}/sign", response_model=MandateView)
def sign_intent(
    intent_id: str, body: Assertion, user_id: Caller, conn: Conn, moment: Now
) -> dict:
    try:
        sign_mandate(conn, intent_id, user_id=user_id, assertion=body.model_dump(), now=moment)
    except MandateNotFound as e:
        raise _not_found(e) from e
    except TransitionRejected as e:
        raise refusal(409, e.reason.value) from e
    except passkeys.PasskeyRejected as e:
        raise refusal(e.status, e.reason) from e
    return intents.mandate_view(conn, intents.own_row(conn, intent_id, user_id), now=moment)


@router.get("/intents", response_model=list[MandateView])
def list_intents(user_id: Caller, conn: Conn, moment: Now) -> list[dict]:
    return intents.list_mandates(conn, user_id, now=moment)


@router.get("/intents/{intent_id}", response_model=IntentDetail)
def read_intent(intent_id: str, user_id: Caller, conn: Conn, moment: Now) -> JSONResponse:
    try:
        return JSONResponse(intents.intent_detail(conn, intent_id, user_id, now=moment))
    except MandateNotFound as e:
        raise _not_found(e) from e
