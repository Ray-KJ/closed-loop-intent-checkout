"""Mandates: create a DRAFT, edit it, register it, and check an agent's pick against its slots.

A mandate holds 1 to 3 slots, each with its own `hard` and `soft`, plus a mandate-level
`max_total` (D25, contracts §1). The models validate every client-shaped input and sort
and dedupe the set-valued lists (`hard.color`, `seller_allowlist`) in code-point order on
every write, so two lists with the same members sign the same (D26). A mandate's
`category` is one of the three or `null`, and slot ids, soft ids, soft texts and seller
names are never blank, matching the LLM service's agent request (C36). A bad input raises
pydantic.ValidationError before anything is written.

create_mandate stores a DRAFT whose `expires_at` Core sets to `created_at` + 24 h; a draft
may be unbounded, but a ceiling, when given, is at least 1 (C17). edit_draft changes a
DRAFT's `slots`, `max_total`, `expires_at` and `seller_allowlist` (D28, D35); a new expiry
must lie in `now + 1 h <= expires_at <= now + 30 d`. check_vocabulary refuses a colour or
size outside the catalog with the allowed values; the routes call it before create and
edit. register_mandate locks the row, moves it DRAFT -> REGISTERED through
lifecycle.check_transition (D13, D16), refuses it with every failing reason (`unbounded`,
then the expiry range), and returns the passkey challenge: the raw 32-byte sha256 over the
canonical signed fields (contracts Conventions "Hashes", §1 "What gets signed").
sign_mandate verifies the user's passkey assertion over that challenge and moves
REGISTERED -> APPROVED. Each answers only to the mandate's own user: another user's
mandate is not found, the same as a missing one (D37). check_pick is pure: it returns
every failing reason of a pick in the contract's fixed order (§5 "Core <-> LLM service").

Lines marked `# rule:` are each guarded by a deletion test.
"""

import hashlib
import secrets
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Literal, TypedDict, get_args

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    TypeAdapter,
    field_validator,
    with_config,
)

from core import catalog, lifecycle, passkeys
from core.canonical import canonical_json
from core.catalog import SIZES
from core.db import require_transaction
from core.lifecycle import Move, TransitionRejected, check_transition

# Strict: a signed value is never coerced (True, 1.0 and "1" are not the integer 1).
_MODEL_CONFIG = ConfigDict(extra="forbid", strict=True)

# One size set for every category (D29).
_SIZES = frozenset(SIZES)

# The three categories (D24).
_CATEGORIES = frozenset(get_args(catalog.Category))

# The passkey challenge covers these and nothing else (contracts §1 "What gets signed").
_SIGNED_FIELDS = (
    "intent_id",
    "user_id",
    "mode",
    "slots",
    "max_total",
    "seller_allowlist",
    "expires_at",
)

_INSERT_MANDATE = (
    "INSERT INTO mandates (intent_id, user_id, raw_request, mode, slots, max_total,"
    " seller_allowlist, expires_at, status, created_at)"
    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'DRAFT', %s)"
)
_INSERT_LOG = (
    "INSERT INTO mandate_log (intent_id, from_status, to_status, actor, reason, at)"
    " VALUES (%s, %s, %s, %s, %s, %s)"
)
_LOCK_MANDATE = (
    "SELECT intent_id, user_id, raw_request, mode, slots, max_total, seller_allowlist,"
    " expires_at, status, signature, checkout_hash, created_at"
    " FROM mandates WHERE intent_id = %s FOR UPDATE"
)
_STORE_SIGNATURE = "UPDATE mandates SET signature = %s WHERE intent_id = %s"
_SIGNATURE_FIELDS = ("credential_id", "authenticator_data", "client_data_json", "signature")


class Soft(BaseModel):
    model_config = _MODEL_CONFIG

    id: str
    text: str

    @field_validator("id")
    @classmethod
    def _id(cls, soft_id: str) -> str:
        if not soft_id.strip():  # rule: soft_id_not_blank
            raise ValueError("soft id must not be blank")
        return soft_id

    @field_validator("text")
    @classmethod
    def _text(cls, text: str) -> str:
        if not text.strip():  # rule: soft_text_not_blank
            raise ValueError("soft text must not be blank")
        return text


class Hard(BaseModel):
    """Every field is required; all but `qty` may be null (no constraint)."""

    model_config = _MODEL_CONFIG

    category: str | None
    color: list[str] | None
    size: str | None
    max_price: int | None
    qty: int

    @field_validator("category")
    @classmethod
    def _category(cls, category: str | None) -> str | None:
        if category is not None and category not in _CATEGORIES:  # rule: category_in_set
            raise ValueError("category must be one of Trousers, T-shirt, Dress")
        return category

    @field_validator("qty")
    @classmethod
    def _qty(cls, qty: int) -> int:
        if qty < 1:  # rule: qty_at_least_one
            raise ValueError("qty must be at least 1")
        return qty

    @field_validator("max_price")
    @classmethod
    def _max_price(cls, max_price: int | None) -> int | None:
        if max_price is not None and max_price < 1:  # rule: max_price_at_least_one
            raise ValueError("max_price must be at least 1")
        return max_price

    @field_validator("size")
    @classmethod
    def _size(cls, size: str | None) -> str | None:
        if size is not None and size not in _SIZES:  # rule: size_in_set
            raise ValueError("size must be one of XS, S, M, L, XL")
        return size

    @field_validator("color")
    @classmethod
    def _color(cls, color: list[str] | None) -> list[str] | None:
        if color == []:  # rule: color_not_empty
            raise ValueError("color must not be empty")
        color = sorted(set(color)) if color is not None else None  # rule: color_set
        return color


class Slot(BaseModel):
    model_config = _MODEL_CONFIG

    id: str
    hard: Hard
    soft: list[Soft]

    @field_validator("id")
    @classmethod
    def _id(cls, slot_id: str) -> str:
        if not slot_id.strip():  # rule: slot_id_not_blank
            raise ValueError("slot id must not be blank")
        return slot_id

    @field_validator("soft")
    @classmethod
    def _soft(cls, soft: list[Soft]) -> list[Soft]:
        if len({s.id for s in soft}) != len(soft):  # rule: unique_soft_ids
            raise ValueError("duplicate soft id")
        return soft


class PickItem(BaseModel):
    model_config = _MODEL_CONFIG

    slot: str
    variant_id: str
    qty: int


def _allowlist(sellers: list[str] | None) -> list[str] | None:
    """`null` means any seller; a list is a non-empty set (D31). Shared by create and edit."""
    if sellers == []:  # rule: allowlist_not_empty
        raise ValueError("seller_allowlist must not be empty")
    if sellers and any(not s.strip() for s in sellers):  # rule: allowlist_names_not_blank
        raise ValueError("seller names must not be blank")
    sellers = sorted(set(sellers)) if sellers is not None else None  # rule: allowlist_set
    return sellers


def _fits_signed_form(moment: datetime) -> bool:
    """Whether the time, moved to UTC, has a four-digit year, so _format_time writes a value
    _parse_time reads back. Never raises: a time with no offset is read as local time."""
    try:
        moment = moment.astimezone(UTC)
    except OverflowError:  # past 9999-12-31 or before 0001-01-01 once moved to UTC
        return False
    if moment.year < 1000:  # rule: four_digit_year
        return False
    return True


def _signed_expiry(text: str) -> str:
    """An RFC 3339 time with an offset, in the signed form: UTC, whole seconds, literal Z."""
    moment = datetime.fromisoformat(text)
    if moment.utcoffset() is None:  # rule: expires_at_has_offset
        raise ValueError("expires_at needs an offset")
    if not _fits_signed_form(moment):  # rule: expires_at_fits_signed_form
        raise ValueError("expires_at must lie in the years 1000 to 9999 in UTC")
    moment = moment.astimezone(UTC)  # rule: expires_at_to_utc
    return _format_time(moment.replace(microsecond=0))


def _check_slots(slots: list[Slot]) -> list[Slot]:
    """1 to 3 slots with distinct ids. Shared by create and edit."""
    if not slots:  # rule: slots_not_empty
        raise ValueError("a mandate needs at least 1 slot")
    if len(slots) > 3:  # rule: slots_at_most_three
        raise ValueError("a mandate has at most 3 slots")
    if len({s.id for s in slots}) != len(slots):  # rule: unique_slot_ids
        raise ValueError("duplicate slot id")
    return slots


def _max_total(max_total: int | None) -> int | None:
    """`null` means no mandate-level ceiling; a ceiling is at least 1 (C17). Shared by create
    and edit."""
    if max_total is not None and max_total < 1:  # rule: max_total_at_least_one
        raise ValueError("max_total must be at least 1")
    return max_total


_Allowlist = Annotated[list[str] | None, AfterValidator(_allowlist)]
_Slots = Annotated[list[Slot], AfterValidator(_check_slots)]
_MaxTotal = Annotated[int | None, AfterValidator(_max_total)]


class _Draft(BaseModel):
    """The client-shaped fields of create_mandate, validated together."""

    model_config = _MODEL_CONFIG

    mode: Literal["autonomous", "confirm"]
    slots: _Slots
    max_total: _MaxTotal
    seller_allowlist: _Allowlist


@with_config(_MODEL_CONFIG)
class _Changes(TypedDict, total=False):
    """The client-shaped changes of edit_draft, like a PATCH body: a key left out is
    unchanged, and any other key is refused."""

    slots: _Slots
    max_total: _MaxTotal
    expires_at: Annotated[str, AfterValidator(_signed_expiry)]
    seller_allowlist: _Allowlist


_CHANGES = TypeAdapter(_Changes)


class Reason(StrEnum):
    """Why a mandate was refused."""

    UNBOUNDED = "unbounded"
    EXPIRES_TOO_SOON = "expires_too_soon"
    EXPIRES_TOO_LATE = "expires_too_late"
    NOT_DRAFT = "not_draft"


class MandateRejected(Exception):
    """The mandate may not be registered or edited; `reasons` lists every failing reason in
    the order found. Deliberately not a ValueError, so a programming error is never caught
    as a rejection (as with CheckoutRejected)."""

    def __init__(self, reasons: list[Reason]) -> None:
        super().__init__(", ".join(reason.value for reason in reasons))
        self.reasons = list(reasons)


class MandateNotFound(LookupError):
    """No mandate has this intent_id, or it belongs to another user (D37)."""


class UnknownValue(Exception):
    """A `color` or `size` outside the catalog; `allowed` lists the values that exist, in the
    order a refusal shows them."""

    def __init__(self, field: str, allowed: list[str]) -> None:
        super().__init__(f"unknown {field}; allowed: {', '.join(allowed)}")
        self.field = field
        self.allowed = list(allowed)


def create_mandate(
    conn: Connection,
    *,
    user_id: str,
    raw_request: str,
    mode: Literal["autonomous", "confirm"],
    slots: list[dict],
    max_total: int | None,
    seller_allowlist: list[str] | None,
    intent_id: str | None = None,
    now: datetime | None = None,
) -> str:
    """Store a DRAFT mandate and its creation log entry; return its intent_id.

    Raises TypeError for a `now` without a timezone, and pydantic.ValidationError for an
    input that does not fit the models or breaks a structural limit; nothing is written.
    A duplicate intent_id raises psycopg's UniqueViolation. The spending ceiling is not
    checked: a draft may be unbounded (contracts §1).
    """
    if now is None:
        now = datetime.now(UTC)
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise TypeError(f"now must be a timezone-aware datetime, got {now!r}")
    draft = _Draft.model_validate(
        {
            "mode": mode,
            "slots": slots,
            "max_total": max_total,
            "seller_allowlist": seller_allowlist,
        }
    )
    if intent_id is None:
        intent_id = "int_" + secrets.token_hex(8)
    expires_at = _format_time(now.astimezone(UTC).replace(microsecond=0) + timedelta(hours=24))
    allowlist = draft.seller_allowlist
    with conn.transaction():
        conn.execute(
            _INSERT_MANDATE,
            [
                intent_id,
                user_id,
                raw_request,
                draft.mode,
                _slots_json(draft.slots),
                draft.max_total,
                Jsonb(allowlist) if allowlist is not None else None,
                expires_at,
                now,
            ],
        )
        conn.execute(_INSERT_LOG, [intent_id, None, "DRAFT", "user", "created", now])
    return intent_id


def edit_draft(
    conn: Connection,
    intent_id: str,
    *,
    user_id: str,
    changes: dict,
    now: datetime | None = None,
) -> None:
    """Change a DRAFT's `slots`, `max_total`, `expires_at` and `seller_allowlist`; the edit
    itself writes no log entry.

    `changes` is client-shaped, like a PATCH body: the keys `slots` (validated as at create),
    `max_total` (`null` or at least 1), `expires_at` (an RFC 3339 time with an offset, stored
    in the signed form) and `seller_allowlist` (`null` or a non-empty list, stored as a
    sorted set); a key left out is unchanged. Colours and sizes are not checked against the
    catalog here: the route calls check_vocabulary first.

    Every call, `changes={}` included, locks the row and checks the owner, the status and the
    expiry, as register does. An empty edit on a live DRAFT writes nothing. On a DRAFT whose
    expiry has passed, any edit, empty or not, is not applied: the move to EXPIRED is
    committed, then TransitionRejected(EXPIRED) is raised (D16, D28).

    Raises TypeError for a `now` without a timezone and pydantic.ValidationError for changes
    that do not fit (an `expires_at` outside the years 1000 to 9999 in UTC included), both
    before any read. Raises MandateNotFound for a missing mandate or another user's,
    MandateRejected([NOT_DRAFT]) if it is not a DRAFT, and MandateRejected(reasons) for a new
    expiry out of range; nothing is written in those cases.
    """
    if now is None:
        now = datetime.now(UTC)
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise TypeError(f"now must be a timezone-aware datetime, got {now!r}")
    edit = _CHANGES.validate_python(changes)
    with conn.transaction():
        # The status and expiry checks read this locked row (D13).
        row = _lock_own(conn, intent_id, user_id)
        if row["status"] != "DRAFT":  # rule: edit_only_draft
            raise MandateRejected([Reason.NOT_DRAFT])
        expiry = _expiry_move(row, now)
        if expiry is None:
            _apply_edit(conn, intent_id, edit, now)
            return
        _record_move(conn, intent_id, expiry, "expired", now)  # rule: persist_expiry_on_edit
    # Raised outside the block, so the EXPIRED move above is committed, not rolled back.
    raise TransitionRejected(lifecycle.Reason.EXPIRED, expiry)


def register_mandate(
    conn: Connection, intent_id: str, *, user_id: str, now: datetime | None = None
) -> bytes:
    """Move the mandate DRAFT -> REGISTERED and return the raw 32-byte passkey challenge.

    Raises MandateNotFound if there is no such mandate or it belongs to another user (D37),
    MandateRejected(reasons) with every failing reason in order (`unbounded` if it has no
    spending ceiling, then `expires_too_soon` or `expires_too_late` if the stored expiry is
    out of range), and TransitionRejected if the lifecycle refuses the move; nothing is
    written in those cases, except that an expired mandate's move to EXPIRED is committed
    before the TransitionRejected is raised (D16). TypeError for a naive `now` comes from
    check_transition.
    """
    if now is None:
        now = datetime.now(UTC)
    with conn.transaction():
        # The owner, ceiling and range checks and the challenge all read this locked row (D13).
        row = _lock_own(conn, intent_id, user_id)
        try:
            move = check_transition(
                row["status"], "REGISTERED", actor="user", expires_at=row["expires_at"], now=now
            )
        except TransitionRejected as e:
            if e.move is None:
                raise
            expired = e
            _record_move(conn, intent_id, e.move, "expired", now)  # rule: persist_expiry
        else:
            reasons: list[Reason] = []
            if _unbounded(row):  # rule: unbounded
                reasons.append(Reason.UNBOUNDED)
            reasons.extend(_expiry_reasons(row["expires_at"], now))  # rule: range_at_register
            if reasons:  # rule: reject_at_register
                raise MandateRejected(reasons)
            _record_move(conn, intent_id, move, "registered", now)
            return mandate_challenge(row)
    # Raised outside the block, so the EXPIRED move above is committed, not rolled back.
    raise expired


def sign_mandate(
    conn: Connection, intent_id: str, *, user_id: str, assertion: dict, now: datetime
) -> None:
    """Verify the user's passkey assertion over the mandate's challenge and move it
    REGISTERED -> APPROVED, storing the four assertion strings as `signature`.

    `assertion` is the /sign body: `credential_id`, `authenticator_data`, `client_data_json`
    and `signature`, base64url strings. The credential row is locked and its sign count
    updated in this same transaction (passkeys.verify_assertion), so two concurrent signs
    with one credential cannot both pass the count check.

    Raises MandateNotFound for a missing mandate or another user's (D37), TransitionRejected
    if the lifecycle refuses the move, and passkeys.PasskeyRejected if the assertion fails;
    nothing is written in those cases, except that an expired mandate's move to EXPIRED is
    committed before the TransitionRejected is raised (D16).
    """
    with conn.transaction():
        # The status, expiry and challenge all read this locked row (D13).
        row = _lock_own(conn, intent_id, user_id)
        try:
            move = check_transition(
                row["status"], "APPROVED", actor="user", expires_at=row["expires_at"], now=now
            )
        except TransitionRejected as e:
            if e.move is None:  # rule: sign_reraises_other_rejection
                raise
            expired = e
            _record_move(conn, intent_id, e.move, "expired", now)  # rule: persist_expiry_on_sign
        else:
            passkeys.verify_assertion(
                conn, user_id=row["user_id"], assertion=assertion, challenge=mandate_challenge(row)
            )
            signature = {key: assertion[key] for key in _SIGNATURE_FIELDS}
            conn.execute(_STORE_SIGNATURE, [Jsonb(signature), intent_id])  # rule: store_signature
            _record_move(conn, intent_id, move, "signed", now)
            return
    # Raised outside the block, so the EXPIRED move above is committed, not rolled back.
    raise expired


def check_vocabulary(conn: Connection, slots: list[dict]) -> None:
    """Raise UnknownValue for the first `hard.color` value no variant has (in stock or not)
    or the first `hard.size` outside XS-XL, slot by slot, colours before size.

    Reads `slots` as plain dicts, client- or parse-shaped, and skips anything of the wrong
    type: model validation reports those. Writes nothing.
    """
    known: list[str] | None = None
    for slot in slots:
        hard = slot.get("hard") if isinstance(slot, dict) else None
        if not isinstance(hard, dict):
            continue
        colors = hard.get("color")
        for color in colors if isinstance(colors, list) else []:
            if not isinstance(color, str):
                continue
            if known is None:
                known = catalog.catalog_colors(conn)
            if color not in known:  # rule: color_in_catalog
                raise UnknownValue("color", known)
        size = hard.get("size")
        if not isinstance(size, str):
            continue
        if size not in SIZES:  # rule: size_unknown_value
            raise UnknownValue("size", list(SIZES))


def check_pick(
    slots: Sequence[Slot], items: Sequence[PickItem], sellers: Mapping[str, str]
) -> list[dict]:
    """Every failing reason of a pick, grouped by code in the contract's order; [] if none.

    `sellers` maps each catalog variant_id the caller looked up to its seller_id; a
    variant_id not in it is unknown. Pure: no database, no clock, never raises for a bad
    pick.
    """
    checks = [
        _unknown_variants,  # rule: unknown_variant
        _unknown_slots,  # rule: unknown_slot
        _duplicate_slots,  # rule: duplicate_slot
        _unfilled_slots,  # rule: unfilled_slot
        _qty_mismatches,  # rule: qty_mismatch
        _mixed_sellers,  # rule: mixed_sellers
    ]
    return [entry for check in checks for entry in check(slots, items, sellers)]


def _format_time(moment: datetime) -> str:
    """The signed time format: second precision, literal Z (contracts Conventions)."""
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_time(text: str) -> datetime:
    """The inverse of _format_time, for a string Core wrote."""
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _expiry_reasons(expires_at: str, now: datetime) -> list[Reason]:
    """The range `now + 1 h <= expires_at <= now + 30 d`, both bounds allowed (D28)."""
    moment = _parse_time(expires_at)
    reasons = []
    if moment < now + timedelta(hours=1):  # rule: expires_too_soon
        reasons.append(Reason.EXPIRES_TOO_SOON)
    if moment > now + timedelta(days=30):  # rule: expires_too_late
        reasons.append(Reason.EXPIRES_TOO_LATE)
    return reasons


def _lock_own(conn: Connection, intent_id: str, user_id: str) -> dict:
    """Lock the mandate row; another user's mandate is not found, like a missing one (D37)."""
    row = conn.cursor(row_factory=dict_row).execute(_LOCK_MANDATE, [intent_id]).fetchone()
    if row is None:
        raise MandateNotFound(intent_id)
    if row["user_id"] != user_id:  # rule: owner_only
        raise MandateNotFound(intent_id)
    return row


def _expiry_move(row: Mapping, now: datetime) -> Move | None:
    """The move to EXPIRED if the stored expiry has passed, else None; lifecycle decides."""
    try:
        return check_transition(
            row["status"], "EXPIRED", actor="platform_ops", expires_at=row["expires_at"], now=now
        )
    except TransitionRejected as e:
        if e.reason != lifecycle.Reason.NOT_EXPIRED:  # rule: edit_reraises_other_rejection
            raise
        return None


def _apply_edit(conn: Connection, intent_id: str, edit: dict, now: datetime) -> None:
    """Range-check a new expiry, then write only the fields the edit gives."""
    new_expiry = edit.get("expires_at")
    reasons: list[Reason] = []
    reasons += _expiry_reasons(new_expiry, now) if new_expiry else []  # rule: range_at_edit
    if reasons:  # rule: reject_at_edit
        raise MandateRejected(reasons)
    if "expires_at" in edit:
        conn.execute(
            "UPDATE mandates SET expires_at = %s WHERE intent_id = %s", [new_expiry, intent_id]
        )
    if "slots" in edit:  # rule: slots_only_if_given
        conn.execute(
            "UPDATE mandates SET slots = %s WHERE intent_id = %s",
            [_slots_json(edit.get("slots")), intent_id],
        )
    if "max_total" in edit:  # rule: max_total_only_if_given
        conn.execute(
            "UPDATE mandates SET max_total = %s WHERE intent_id = %s",
            [edit.get("max_total"), intent_id],
        )
    if "seller_allowlist" not in edit:  # rule: allowlist_only_if_given
        return
    sellers = edit.get("seller_allowlist")
    conn.execute(
        "UPDATE mandates SET seller_allowlist = %s WHERE intent_id = %s",
        [Jsonb(sellers) if sellers is not None else None, intent_id],
    )


def _record_move(conn: Connection, intent_id: str, move: Move, reason: str, at: datetime) -> None:
    """Persist a status change and write its §4 log entry."""
    require_transaction(conn)
    conn.execute("UPDATE mandates SET status = %s WHERE intent_id = %s", [move.to, intent_id])
    conn.execute(_INSERT_LOG, [intent_id, move.from_, move.to, move.actor, reason, at])


def _unbounded(row: Mapping) -> bool:
    """No max_total, and at least one slot without a max_price (contracts §1)."""
    return row["max_total"] is None and any(s["hard"]["max_price"] is None for s in row["slots"])


def _slots_json(slots: list[Slot] | None) -> Jsonb | None:
    """Validated slots as stored jsonb; `None` (only with an edit's guard forced) is SQL null."""
    return Jsonb([slot.model_dump() for slot in slots]) if slots is not None else None


def mandate_challenge(row: Mapping) -> bytes:
    """sha256 over the canonical signed fields of the stored row, as 32 raw bytes: the
    challenge of /register, /sign and `signing_options`."""
    payload = {**row, "created_at": row["created_at"].isoformat()}
    payload = {key: payload[key] for key in _SIGNED_FIELDS}  # rule: signed_fields_only
    return hashlib.sha256(canonical_json(payload)).digest()


def _unknown_variants(slots, items, sellers) -> list[dict]:
    return [
        {"code": "unknown_variant", "item": i}
        for i, item in enumerate(items)
        if item.variant_id not in sellers
    ]


def _unknown_slots(slots, items, sellers) -> list[dict]:
    ids = {slot.id for slot in slots}
    return [
        {"code": "unknown_slot", "item": i} for i, item in enumerate(items) if item.slot not in ids
    ]


def _duplicate_slots(slots, items, sellers) -> list[dict]:
    counts = Counter(item.slot for item in items)
    return [{"code": "duplicate_slot", "slot": slot.id} for slot in slots if counts[slot.id] >= 2]


def _unfilled_slots(slots, items, sellers) -> list[dict]:
    counts = Counter(item.slot for item in items)
    return [{"code": "unfilled_slot", "slot": slot.id} for slot in slots if counts[slot.id] == 0]


def _qty_mismatches(slots, items, sellers) -> list[dict]:
    # Tests slot membership itself, so an unknown slot is skipped even without unknown_slot.
    wanted = {slot.id: slot.hard.qty for slot in slots}
    return [
        {"code": "qty_mismatch", "item": i}
        for i, item in enumerate(items)
        if item.slot in wanted and item.qty != wanted[item.slot]
    ]


def _mixed_sellers(slots, items, sellers) -> list[dict]:
    found = sorted({sellers[item.variant_id] for item in items if item.variant_id in sellers})
    return [{"code": "mixed_sellers", "sellers": found}] if len(found) > 1 else []
