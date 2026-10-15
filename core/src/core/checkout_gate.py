"""The checkout gate: whether a mandate may pay for a cart, as a pure function.

The checkout transaction (D4, D13) calls this after locking the mandate and wallet rows.
The gate only decides; it moves no state, writes no log and reads no clock.

Checks run in the order of contracts §4 and core/CLAUDE.md (state, expiry, hash, mode,
verdict); the first one that fails is the reason. A rejection raises CheckoutRejected
rather than returning a result, so a caller that forgets to check fails closed: the
exception aborts the transaction instead of letting money move.
"""

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from enum import StrEnum

from core.canonical import canonical_hash


class Reason(StrEnum):
    """Why checkout was rejected. The fixed list from the checkout-gate brief."""

    TERMINAL_STATE = "terminal_state"
    ALREADY_FULFILLING = "already_fulfilling"
    NOT_APPROVED = "not_approved"
    INVALID_EXPIRES_AT = "invalid_expires_at"
    EXPIRED = "expired"
    NO_CHECKOUT_HASH = "no_checkout_hash"
    CART_HASH_MISMATCH = "cart_hash_mismatch"
    CONFIRM_NOT_IMPLEMENTED = "confirm_not_implemented"
    UNKNOWN_MODE = "unknown_mode"
    VERDICT_MISSING = "verdict_missing"
    VERDICT_NOT_FOR_THIS_CART = "verdict_not_for_this_cart"
    VERDICT_NOT_PASS = "verdict_not_pass"


class CheckoutRejected(Exception):
    """Checkout may not proceed. Deliberately not a ValueError or TypeError, so a
    programming error (naive `now`, a float in the cart) is never caught as a rejection."""

    def __init__(self, reason: Reason) -> None:
        super().__init__(reason.value)
        self.reason = reason


TERMINAL_STATES = frozenset(
    {"COMPLETED", "COMPLETED_WITH_EXCEPTIONS", "FAILED", "REVOKED", "EXPIRED"}
)

# C2: second precision, literal Z. ASCII digits only (\d also matches other scripts).
_EXPIRES_AT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


def check_checkout(
    mandate: Mapping,
    cart: Mapping,
    verdict: Mapping | None,
    *,
    now: datetime,
) -> None:
    """Return None if checkout may proceed; raise CheckoutRejected with one Reason if not.

    Raises TypeError for a `now` without a timezone, and ValueError for a status that is
    not a lifecycle state (§4): both are bugs upstream, not rejections.
    """
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise TypeError(f"now must be a timezone-aware datetime, got {now!r}")

    status = mandate["status"]
    if status in TERMINAL_STATES:
        raise CheckoutRejected(Reason.TERMINAL_STATE)
    if status == "FULFILLING":
        raise CheckoutRejected(Reason.ALREADY_FULFILLING)
    if status in ("DRAFT", "REGISTERED"):
        raise CheckoutRejected(Reason.NOT_APPROVED)
    if status != "APPROVED":
        raise ValueError(f"unknown mandate status {status!r}")

    # D16: expiry is checked here, not by a timer, so a stale APPROVED cannot pay.
    expires_at = _parse_expires_at(mandate["expires_at"])
    if expires_at is None:
        raise CheckoutRejected(Reason.INVALID_EXPIRES_AT)
    if now >= expires_at:  # the exact instant is expired, failing closed (C9)
        raise CheckoutRejected(Reason.EXPIRED)

    checkout_hash = mandate["checkout_hash"]
    if checkout_hash is None:
        raise CheckoutRejected(Reason.NO_CHECKOUT_HASH)
    cart_hash = canonical_hash(cart)
    if cart_hash != checkout_hash:
        raise CheckoutRejected(Reason.CART_HASH_MISMATCH)

    mode = mandate["mode"]
    if mode == "confirm":
        # Needs a verified passkey approval of this cart, whose shape is undecided (C11).
        raise CheckoutRejected(Reason.CONFIRM_NOT_IMPLEMENTED)
    if mode != "autonomous":
        raise CheckoutRejected(Reason.UNKNOWN_MODE)

    if verdict is None:
        raise CheckoutRejected(Reason.VERDICT_MISSING)
    # A pass for another cart must not authorize this one (C10).
    if verdict.get("intent_id") != mandate["intent_id"] or verdict.get("cart_hash") != cart_hash:
        raise CheckoutRejected(Reason.VERDICT_NOT_FOR_THIS_CART)
    if verdict.get("overall") != "pass":
        raise CheckoutRejected(Reason.VERDICT_NOT_PASS)


def _parse_expires_at(value: object) -> datetime | None:
    """Parse a C2-format time, or return None if it is not exactly that format."""
    if not isinstance(value, str) or not _EXPIRES_AT.fullmatch(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:  # well-formed but not a real date, e.g. 2026-02-30
        return None
