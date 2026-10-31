"""The mandate routes: create, parse, edit, register, sign, list and read (contracts §5).

The user is always the caller (`X-Demo-User`); a body `user_id` is a validation 422.
Every `/intents/{id}` route answers only for the caller's mandate, and another user's is a
404 like a missing one (D37). Refusals use Core's error body (core.users); a body the
client sent that fails validation is FastAPI's validation 422.

POST /intents/{id}/run stores a running run and answers 202 at once; the run itself
executes after the response, as a background task on a pool connection of its own, never
the request's (D15). Its progress is in the stored events and `GET /intents/{id}`. The
route reads the caller and stores the run on one connection, returned when the route
returns, so the background run holds only its own.

GET /intents/{id}/events streams the mandate's run events (core.stream). The caller and
the ownership check run on a connection returned before the stream starts, so an open
stream holds none of the pool between polls. A `Last-Event-ID` that is not 1 to 18 ASCII
digits counts as no header.

POST /intents builds the mandate from the LLM's parse, which is untrusted model output: a
parse that breaks a mandate rule is Core's refusal, never FastAPI's validation list, whose
`loc` would point at fields the client never sent (C20). A colour or size outside the
catalog is `unknown_value`; any other broken rule is `parse_invalid`, naming the first
error's path and value. POST /intents/parse relays the LLM's parse and stores nothing.

POST /intents/collect relays the LLM's collection result for the chat's unsigned draft, sent
with Core's catalog options, and stores nothing. The draft's fixed input rules are Core's
(contracts §5, C34); catalog colours, readiness and `missing_fields` are the LLM's.

The routes that call the LLM (collect, create and parse) hold no pool connection during the
call. Their caller is read on a connection that is back in the pool before the route runs,
and their reads take a short connection of their own.

Lines marked `# rule:` are each guarded by a deletion test.
"""

import re
from contextlib import ExitStack
from datetime import datetime
from typing import Annotated, Literal, NotRequired, TypedDict, get_args
from uuid import uuid4

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from psycopg import Connection
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from core import checkout, fulfilment, intents, llm, orchestrator, passkeys, payment
from core.catalog import SIZES, Category, catalog_options
from core.checkout_gate import CheckoutRejected
from core.checkout_gate import Reason as GateReason
from core.db import get_conn, get_pool
from core.lifecycle import Reason as TransitionReason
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
from core.stream import event_stream
from core.users import caller, now, refusal, refusals, validation_422

router = APIRouter()

Caller = Annotated[str, Depends(caller)]
Conn = Annotated[Connection, Depends(get_conn)]
Pool = Annotated[ConnectionPool, Depends(get_pool)]


def _short_caller(pool: Pool, x_demo_user: Annotated[str | None, Header()] = None) -> str:
    """FastAPI dependency: the caller, read on a connection that is back in the pool before
    the route runs. The 401 `unknown_user` refusal is users.caller's."""
    with pool.connection() as conn:
        return caller(conn, x_demo_user)


ShortCaller = Annotated[str, Depends(_short_caller)]
# /run's connection is released when the route returns, before the 202 and the background
# run: FastAPI tears down a request-scoped `yield` dependency only after background tasks.
_RUN_CONN_KWARGS = {
    "scope": "function",  # rule: run_conn_released
}
RunConn = Annotated[Connection, Depends(get_conn, **_RUN_CONN_KWARGS)]
# The events route's connection is released before the stream starts, for the same reason.
_EVENTS_CONN_KWARGS = {
    "scope": "function",  # rule: events_conn_released
}
EventsConn = Annotated[Connection, Depends(get_conn, **_EVENTS_CONN_KWARGS)]
Now = Annotated[datetime, Depends(now)]
LLMClient = Annotated[httpx.Client, Depends(llm.client)]

# 1 to 255 printable ASCII characters (contracts §5 "Idempotency").
_KEY = re.compile(r"[\x20-\x7e]{1,255}")
# A Last-Event-ID the stream resumes from: any 18 digits fit Postgres bigint.
_DECIMAL_ID = re.compile(r"[0-9]{1,18}")
# The checkout reasons that mean the cart the user approved is no longer the cart to pay.
_CART_CHANGED = frozenset(
    {GateReason.CART_HASH_MISMATCH, GateReason.NO_CHECKOUT_HASH, GateReason.OUT_OF_STOCK}
)

# /register and GET /intents/{id} carry request options. Their models document the shape in
# OpenAPI, but the routes return a JSONResponse, so FastAPI does not re-validate it: the
# omitted-transports rule in passkeys.request_options is the one guard of that key.

# Request bodies refuse unknown keys at every level and never coerce a value.
_BODY_CONFIG = ConfigDict(extra="forbid", strict=True)

# The chat draft's fixed input rules (POST /intents/collect): amounts up to the largest safe
# integer, at most three slots, D24's categories, D29's sizes, and the confirmable fields.
_MAX_SAFE = 2**53 - 1
_MAX_SLOTS = 3
_CATEGORIES = get_args(Category)
_HARD_FIELDS = ("category", "color", "size", "qty", "max_price")  # rule: confirmable_fields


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


def _check_amount(value: int | None) -> None:
    """A chat amount is null or 1 to 2**53 - 1."""
    if value is not None and value < 1:  # rule: chat_amount_min
        raise ValueError("an amount must be at least 1")
    if value is not None and value > _MAX_SAFE:  # rule: chat_amount_max
        raise ValueError("an amount must be at most 2**53 - 1")


class ChatSoftIn(BaseModel):
    model_config = _BODY_CONFIG

    id: str
    text: str

    @model_validator(mode="after")
    def _rules(self) -> "ChatSoftIn":
        if not self.id.strip():  # rule: chat_soft_id_nonblank
            raise ValueError("a soft id must not be blank")
        if not self.text.strip():  # rule: chat_soft_text_nonblank
            raise ValueError("a soft text must not be blank")
        return self


class ChatHardIn(BaseModel):
    """`qty` may be null: not answered yet. Catalog colours are the LLM's to check."""

    model_config = _BODY_CONFIG  # rule: chat_hard_forbids_extra

    category: str | None
    color: list[str] | None
    size: str | None
    max_price: int | None
    qty: int | None  # rule: chat_qty_nullable

    @model_validator(mode="after")
    def _rules(self) -> "ChatHardIn":
        if self.category not in (None, *_CATEGORIES):  # rule: chat_category_vocab
            raise ValueError("category must be null or one of the catalog categories")
        if self.color == []:  # rule: chat_color_nonempty
            raise ValueError("color must be null or a non-empty list")
        if any(not c.strip() for c in self.color or []):  # rule: chat_color_names_nonblank
            raise ValueError("a colour name must not be blank")
        if self.size not in (None, *SIZES):  # rule: chat_size_vocab
            raise ValueError("size must be null or one of the catalog sizes")
        _check_amount(self.qty)  # rule: chat_qty_amount_checked
        _check_amount(self.max_price)  # rule: chat_max_price_amount_checked
        return self


class ChatSlotIn(BaseModel):
    model_config = _BODY_CONFIG

    id: str
    hard: ChatHardIn
    soft: list[ChatSoftIn]

    @model_validator(mode="after")
    def _rules(self) -> "ChatSlotIn":
        if not self.id.strip():  # rule: chat_slot_id_nonblank
            raise ValueError("a slot id must not be blank")
        if len({s.id for s in self.soft}) != len(self.soft):  # rule: chat_soft_ids_unique
            raise ValueError("soft ids must be unique within a slot")
        return self


class ChatDraftIn(BaseModel):
    """Zero slots are allowed: an out-of-scope first turn has none."""

    model_config = _BODY_CONFIG

    slots: list[ChatSlotIn]
    max_total: int | None

    @model_validator(mode="after")
    def _rules(self) -> "ChatDraftIn":
        if len(self.slots) > _MAX_SLOTS:  # rule: chat_slots_cap
            raise ValueError("a draft has at most 3 slots")
        if len({s.id for s in self.slots}) != len(self.slots):  # rule: chat_slot_ids_unique
            raise ValueError("slot ids must be unique")
        _check_amount(self.max_total)  # rule: chat_max_total_amount_checked
        return self


class CollectRequest(BaseModel):
    model_config = _BODY_CONFIG  # rule: collect_body_forbids_extra

    raw_request: str
    current: ChatDraftIn | None = None
    confirmed_fields: list[str] = []
    pending_switch: bool = False

    @model_validator(mode="after")
    def _rules(self) -> "CollectRequest":
        if not self.raw_request.strip():  # rule: collect_request_nonblank
            raise ValueError("raw_request must not be blank")
        fields = self.confirmed_fields
        slots = self.current.slots if self.current is not None else []
        known = {"max_total"} | {f"{s.id}.hard.{f}" for s in slots for f in _HARD_FIELDS}
        if len(set(fields)) != len(fields):  # rule: confirmations_unique
            raise ValueError("confirmed_fields must not repeat a path")
        if not set(fields) <= known:  # rule: confirmations_known
            raise ValueError("confirmed_fields must name fields of current")
        return self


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


class Approved(TypedDict):
    intent_id: str
    status: Literal["FULFILLING"]
    order_id: str


class RunStarted(TypedDict):
    intent_id: str
    run_id: str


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


class ChatHardOut(TypedDict):
    category: str | None
    color: list[str] | None
    size: str | None
    max_price: int | None
    qty: int | None


class ChatSlotOut(TypedDict):
    id: str
    hard: ChatHardOut
    soft: list[SoftOut]


class ChatDraftOut(TypedDict):
    slots: list[ChatSlotOut]
    max_total: int | None


class CollectOut(TypedDict):
    draft: ChatDraftOut
    status: llm.CollectStatus
    confirmed_fields: list[str]
    missing_fields: list[str]
    reply: str


def _path(loc: tuple) -> str:
    """A pydantic `loc` as a path: keys joined by dots, list positions in brackets."""
    path = ""
    for part in loc:
        path += f"[{part}]" if isinstance(part, int) else (f".{part}" if path else str(part))
    return path


def _not_found(e: MandateNotFound) -> Exception:
    return refusal(404, "not_found")


def _bad_key(key: str) -> RequestValidationError:
    """FastAPI's validation 422 for a malformed `Idempotency-Key`."""
    return RequestValidationError(
        [
            {
                "type": "string_pattern_mismatch",
                "loc": ("header", "idempotency-key"),
                "msg": "Idempotency-Key must be 1 to 255 printable ASCII characters",
                "input": key,
            }
        ]
    )


def idempotency_key(
    key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> str:
    """The request's key, or a fresh one when the header is absent."""
    if key is not None and not _KEY.fullmatch(key):  # rule: key_format
        raise _bad_key(key)
    return key or str(uuid4())


IdempotencyKey = Annotated[str, Depends(idempotency_key)]


@router.post("/intents", status_code=201, response_model=MandateView)
def create_intent(
    body: CreateIntent,
    user_id: ShortCaller,  # rule: create_short_caller
    pool: Pool,
    client: LLMClient,
    moment: Now,
) -> dict:
    try:
        parsed = llm.parse(client, body.raw_request, None)
    except llm.LLMUnavailable as e:
        raise refusal(503, "llm_unavailable") from e
    slots = [slot.model_dump() for slot in parsed.slots]
    with pool.connection() as conn:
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
            raise refusal(
                422, "parse_invalid", field=_path(first["loc"]), value=first["input"]
            ) from e
        return intents.mandate_view(conn, intents.own_row(conn, intent_id, user_id), now=moment)


@router.post("/intents/parse", response_model=ParseOut)
def parse_intent(
    body: ParseRequest,
    user_id: ShortCaller,  # rule: parse_short_caller
    client: LLMClient,
) -> dict:
    current = body.current.model_dump() if body.current is not None else None
    try:
        return llm.parse(client, body.raw_request, current).model_dump()
    except llm.LLMUnavailable as e:
        raise refusal(503, "llm_unavailable") from e


@router.post(
    "/intents/collect",
    response_model=CollectOut,
    dependencies=[Depends(_short_caller)],  # rule: collect_caller
)
def collect_intent(body: CollectRequest, pool: Pool, client: LLMClient) -> dict:
    with ExitStack() as reads:
        conn = reads.enter_context(pool.connection())
        options = catalog_options(conn).model_dump()
        # Released before the LLM call, which can take up to LLM_TIMEOUT_S.
        reads.close()  # rule: collect_conn_released
        try:
            return llm.collect(client, body.model_dump(), options).model_dump()
        except llm.LLMUnavailable as e:
            raise refusal(503, "llm_unavailable") from e


@router.patch("/intents/{intent_id}", response_model=MandateView)
def edit_intent(intent_id: str, body: IntentEdit, user_id: Caller, conn: Conn, moment: Now) -> dict:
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
def sign_intent(intent_id: str, body: Assertion, user_id: Caller, conn: Conn, moment: Now) -> dict:
    try:
        sign_mandate(conn, intent_id, user_id=user_id, assertion=body.model_dump(), now=moment)
    except MandateNotFound as e:
        raise _not_found(e) from e
    except TransitionRejected as e:
        raise refusal(409, e.reason.value) from e
    except passkeys.PasskeyRejected as e:
        raise refusal(e.status, e.reason) from e
    return intents.mandate_view(conn, intents.own_row(conn, intent_id, user_id), now=moment)


@router.post("/intents/{intent_id}/approve-cart", response_model=Approved)
def approve_cart(
    intent_id: str, body: Assertion, user_id: Caller, conn: Conn, moment: Now, key: IdempotencyKey
) -> dict:
    try:
        return checkout.approve_cart(
            conn,
            intent_id,
            user_id=user_id,
            assertion=body.model_dump(),
            idempotency_key=key,
            now=moment,
        )
    except MandateNotFound as e:
        raise _not_found(e) from e
    except checkout.ApproveRefused as e:
        raise refusal(409, e.reason) from e
    except TransitionRejected as e:
        invalid = e.reason == TransitionReason.INVALID_EXPIRES_AT
        raise refusal(409, "expired" if invalid else e.reason.value) from e
    except CheckoutRejected as e:
        if e.reason in _CART_CHANGED:
            raise refusal(409, "cart_changed") from e
        if e.reason == GateReason.VERDICT_FAIL:
            raise refusal(409, GateReason.VERDICT_FAIL.value) from e
        raise  # any other reason is a bug upstream: fail closed as a 500
    except payment.PaymentRejected as e:
        if e.reason == payment.Reason.INSUFFICIENT_FUNDS:
            raise refusal(409, e.reason.value) from e
        raise
    except passkeys.PasskeyRejected as e:
        raise refusal(e.status, e.reason) from e


@router.post("/intents/{intent_id}/revoke", response_model=MandateView)
def revoke_intent(intent_id: str, user_id: Caller, conn: Conn, moment: Now) -> dict:
    try:
        fulfilment.revoke(conn, intent_id, user_id=user_id, now=moment)
    except MandateNotFound as e:
        raise _not_found(e) from e
    except TransitionRejected as e:
        raise refusal(409, e.reason.value) from e
    return intents.mandate_view(conn, intents.own_row(conn, intent_id, user_id), now=moment)


def _run_caller(conn: RunConn, x_demo_user: Annotated[str | None, Header()] = None) -> str:
    """`/run`'s caller, read on the route's own connection; the 401 is users.caller's."""
    return caller(conn, x_demo_user)


@router.post("/intents/{intent_id}/run", status_code=202, response_model=RunStarted)
def run_intent(
    intent_id: str,
    user_id: Annotated[str, Depends(_run_caller)],
    conn: RunConn,
    moment: Now,
    request: Request,
    tasks: BackgroundTasks,
) -> dict:
    try:
        run_id = orchestrator.start_user_run(conn, intent_id, user_id=user_id, now=moment)
    except MandateNotFound as e:
        raise _not_found(e) from e
    except orchestrator.RunRefused as e:
        raise refusal(409, e.reason) from e
    state = request.app.state
    tasks.add_task(
        orchestrator.execute_run,
        state.pool,
        run_id,
        agent=state.agent,
        llm=state.llm,
        clock=state.clock,
    )
    return {"intent_id": intent_id, "run_id": run_id}


def _events_caller(conn: EventsConn, x_demo_user: Annotated[str | None, Header()] = None) -> str:
    """The events route's caller, read on the route's own connection; the 401 is users.caller's."""
    return caller(conn, x_demo_user)


@router.get(
    "/intents/{intent_id}/events",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": 'The run events as server-sent events (contracts §5 "Events stream").',
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
def stream_events(
    intent_id: str,
    user_id: Annotated[str, Depends(_events_caller)],
    conn: EventsConn,
    request: Request,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    ok = last_event_id is not None
    ok = ok and _DECIMAL_ID.fullmatch(last_event_id) is not None  # rule: last_event_id_decimal
    after = int(last_event_id) if ok else None
    state = request.app.state
    try:
        intents.own_row(conn, intent_id, user_id)  # rule: events_owner_checked
        stream = event_stream(
            state.pool,
            intent_id,
            last_event_id=after,
            clock=state.clock,
            poll_s=state.events_poll_s,
            keepalive_s=state.events_keepalive_s,
        )
    except MandateNotFound as e:
        raise _not_found(e) from e
    return StreamingResponse(
        stream, media_type="text/event-stream", headers={"Cache-Control": "no-cache"}
    )


@router.get("/intents", response_model=list[MandateView])
def list_intents(user_id: Caller, conn: Conn, moment: Now) -> list[dict]:
    return intents.list_mandates(conn, user_id, now=moment)


@router.get("/intents/{intent_id}", response_model=IntentDetail)
def read_intent(intent_id: str, user_id: Caller, conn: Conn, moment: Now) -> JSONResponse:
    try:
        return JSONResponse(intents.intent_detail(conn, intent_id, user_id, now=moment))
    except MandateNotFound as e:
        raise _not_found(e) from e
