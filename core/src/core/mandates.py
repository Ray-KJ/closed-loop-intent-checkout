"""Mandates: create a DRAFT, register it, and check an agent's pick against its slots.

A mandate holds 1 to 3 slots, each with its own `hard` and `soft`, plus a mandate-level
`max_total` (D25, contracts §1). The models validate every client-shaped input and sort
and dedupe the set-valued lists (`hard.color`, `seller_allowlist`) in code-point order on
every write, so two lists with the same members sign the same (D26). A bad input raises
pydantic.ValidationError before anything is written.

create_mandate stores a DRAFT whose `expires_at` Core sets to `created_at` + 24 h; a draft
may be unbounded. register_mandate locks the row, moves it DRAFT -> REGISTERED through
lifecycle.check_transition (D13, D16), refuses an unbounded mandate, and returns the
passkey challenge: the raw 32-byte sha256 over the canonical signed fields (contracts
Conventions "Hashes", §1 "What gets signed"). check_pick is pure: it returns every failing
reason of a pick in the contract's fixed order (§5 "Core <-> LLM service").

Lines marked `# rule:` are each guarded by a deletion test.
"""

import hashlib
import secrets
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Literal

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, field_validator

from core.canonical import canonical_json
from core.db import require_transaction
from core.lifecycle import Move, TransitionRejected, check_transition

# Strict: a signed value is never coerced (True, 1.0 and "1" are not the integer 1).
_MODEL_CONFIG = ConfigDict(extra="forbid", strict=True)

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


class Soft(BaseModel):
    model_config = _MODEL_CONFIG

    id: str
    text: str


class Hard(BaseModel):
    """Every field is required; all but `qty` may be null (no constraint)."""

    model_config = _MODEL_CONFIG

    category: str | None
    color: list[str] | None
    size: str | None
    max_price: int | None
    qty: int

    @field_validator("qty")
    @classmethod
    def _qty(cls, qty: int) -> int:
        if qty < 1:  # rule: qty_at_least_one
            raise ValueError("qty must be at least 1")
        return qty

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


class _Draft(BaseModel):
    """The client-shaped fields of create_mandate, validated together."""

    model_config = _MODEL_CONFIG

    mode: Literal["autonomous", "confirm"]
    slots: list[Slot]
    max_total: int | None
    seller_allowlist: list[str] | None

    @field_validator("slots")
    @classmethod
    def _slots(cls, slots: list[Slot]) -> list[Slot]:
        if not slots:  # rule: slots_not_empty
            raise ValueError("a mandate needs at least 1 slot")
        if len(slots) > 3:  # rule: slots_at_most_three
            raise ValueError("a mandate has at most 3 slots")
        if len({s.id for s in slots}) != len(slots):  # rule: unique_slot_ids
            raise ValueError("duplicate slot id")
        return slots

    @field_validator("seller_allowlist")
    @classmethod
    def _allowlist(cls, sellers: list[str] | None) -> list[str] | None:
        sellers = sorted(set(sellers)) if sellers is not None else None  # rule: allowlist_set
        return sellers


class Reason(StrEnum):
    """Why a mandate was refused."""

    UNBOUNDED = "unbounded"


class MandateRejected(Exception):
    """The mandate may not be registered. Deliberately not a ValueError, so a programming
    error is never caught as a rejection (as with CheckoutRejected)."""

    def __init__(self, reason: Reason) -> None:
        super().__init__(reason.value)
        self.reason = reason


class MandateNotFound(LookupError):
    """No mandate has this intent_id."""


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
                Jsonb([slot.model_dump() for slot in draft.slots]),
                draft.max_total,
                Jsonb(allowlist) if allowlist is not None else None,
                expires_at,
                now,
            ],
        )
        conn.execute(_INSERT_LOG, [intent_id, None, "DRAFT", "user", "created", now])
    return intent_id


def register_mandate(conn: Connection, intent_id: str, *, now: datetime | None = None) -> bytes:
    """Move the mandate DRAFT -> REGISTERED and return the raw 32-byte passkey challenge.

    Raises MandateNotFound if there is no such mandate, MandateRejected(UNBOUNDED) if it
    has no spending ceiling, and TransitionRejected if the lifecycle refuses the move;
    nothing is written in those cases, except that an expired mandate's move to EXPIRED
    is committed before the TransitionRejected is raised (D16). TypeError for a naive
    `now` comes from check_transition.
    """
    if now is None:
        now = datetime.now(UTC)
    with conn.transaction():
        # The ceiling check and the challenge both read this locked row (D13).
        row = conn.cursor(row_factory=dict_row).execute(_LOCK_MANDATE, [intent_id]).fetchone()
        if row is None:
            raise MandateNotFound(intent_id)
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
            if _unbounded(row):  # rule: unbounded
                raise MandateRejected(Reason.UNBOUNDED)
            _record_move(conn, intent_id, move, "registered", now)
            return _challenge(row)
    # Raised outside the block, so the EXPIRED move above is committed, not rolled back.
    raise expired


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


def _record_move(conn: Connection, intent_id: str, move: Move, reason: str, at: datetime) -> None:
    """Persist a status change and write its §4 log entry."""
    require_transaction(conn)
    conn.execute("UPDATE mandates SET status = %s WHERE intent_id = %s", [move.to, intent_id])
    conn.execute(_INSERT_LOG, [intent_id, move.from_, move.to, move.actor, reason, at])


def _unbounded(row: Mapping) -> bool:
    """No max_total, and at least one slot without a max_price (contracts §1)."""
    return row["max_total"] is None and any(s["hard"]["max_price"] is None for s in row["slots"])


def _challenge(row: Mapping) -> bytes:
    """sha256 over the canonical signed fields of the stored row, as 32 raw bytes."""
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
