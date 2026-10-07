"""The lifecycle: whether a mandate may move from one status to another, as a pure function.

Every status change goes through check_transition (contracts §4, core/CLAUDE.md). The
database wrapper calls it after locking the mandate row and re-reading its status (D4,
D13), then persists the returned move and writes the §4 log entry. This module only
decides; it moves no state, writes no log and reads no clock.

Checks run in a fixed order; the first one that fails is the reason. Terminal comes before
expiry, so a finished mandate past its `expires_at` stays finished. A rejection raises
TransitionRejected rather than returning a result, so a caller that forgets to check fails
closed, as with the checkout gate.
"""

from datetime import datetime
from enum import StrEnum
from typing import NamedTuple

from core.checkout_gate import TERMINAL_STATES, _parse_expires_at


class Reason(StrEnum):
    """Why a transition was rejected. The fixed list from the lifecycle brief."""

    TERMINAL_STATE = "terminal_state"
    INVALID_EXPIRES_AT = "invalid_expires_at"
    EXPIRED = "expired"
    NOT_EXPIRED = "not_expired"
    NOT_ALLOWED = "not_allowed"
    WRONG_ACTOR = "wrong_actor"
    ALREADY_SHIPPED = "already_shipped"


class Move(NamedTuple):
    """A status change to persist and log (§4), apart from intent_id, reason and at."""

    from_: str
    to: str
    actor: str


class TransitionRejected(Exception):
    """The transition may not happen. Deliberately not a ValueError or TypeError, so a
    programming error (naive `now`, unknown status) is never caught as a rejection.

    `move` is set only when the mandate has expired: the caller persists and logs it even
    though the request failed (D16). Otherwise it is None.
    """

    def __init__(self, reason: Reason, move: Move | None = None) -> None:
        super().__init__(reason.value)
        self.reason = reason
        self.move = move


NON_TERMINAL = frozenset({"DRAFT", "REGISTERED", "APPROVED", "FULFILLING"})
STATES = NON_TERMINAL | TERMINAL_STATES

ACTORS = frozenset({"user", "agent", "rule_engine", "llm_judge", "platform_ops"})  # §3

# §4 says any non-terminal state expires; FULFILLING is left out because it has already
# paid into escrow, and expiring it would leave no move that releases or refunds (C12).
EXPIRING_STATES = frozenset({"DRAFT", "REGISTERED", "APPROVED"})

# §4 without the creation row: (from, to) -> the one actor allowed to request it.
_ALLOWED = {
    ("DRAFT", "REGISTERED"): "user",
    ("REGISTERED", "APPROVED"): "user",
    ("APPROVED", "FULFILLING"): "platform_ops",
    ("FULFILLING", "COMPLETED"): "platform_ops",
    ("FULFILLING", "COMPLETED_WITH_EXCEPTIONS"): "platform_ops",
    ("FULFILLING", "FAILED"): "platform_ops",
    ("DRAFT", "REVOKED"): "user",
    ("REGISTERED", "REVOKED"): "user",
    ("APPROVED", "REVOKED"): "user",
    ("FULFILLING", "REVOKED"): "user",
    ("DRAFT", "EXPIRED"): "platform_ops",
    ("REGISTERED", "EXPIRED"): "platform_ops",
    ("APPROVED", "EXPIRED"): "platform_ops",
}


def check_transition(
    status: str,
    to: str,
    *,
    actor: str,
    expires_at: object,
    now: datetime,
    shipped: bool | None = None,
) -> Move:
    """Return the Move to persist; raise TransitionRejected with one Reason if not allowed.

    `shipped` is whether the order has shipped (`order.shipped_at` is not null), or None
    when there is no order. It is read only for FULFILLING -> REVOKED.

    Raises TypeError for a `now` without a timezone, and ValueError for a status or actor
    outside §4 and §3, or for `shipped=None` on FULFILLING -> REVOKED: all are bugs
    upstream, not rejections.

    Guards that are actions, not facts, are the caller's job, in the same transaction:
    verifying the passkey signature (REGISTERED -> APPROVED); the checkout gate and the D4
    checkout transaction (APPROVED -> FULFILLING); refunding escrow (-> FAILED, and
    FULFILLING -> REVOKED); and persisting and logging the move, including the expiry
    move carried by a rejection.
    """
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise TypeError(f"now must be a timezone-aware datetime, got {now!r}")
    if status not in STATES:
        raise ValueError(f"unknown mandate status {status!r}")
    if to not in STATES:
        raise ValueError(f"unknown target status {to!r}")
    if actor not in ACTORS:
        raise ValueError(f"unknown actor {actor!r}")

    if status in TERMINAL_STATES:
        raise TransitionRejected(Reason.TERMINAL_STATE)

    # D16: expiry is checked here, not by a timer. The expiry move is always logged as
    # platform_ops, whoever's request noticed it.
    if status in EXPIRING_STATES:
        deadline = _parse_expires_at(expires_at)
        if deadline is None:
            raise TransitionRejected(Reason.INVALID_EXPIRES_AT)
        if now >= deadline:  # the exact instant is expired, failing closed (C9)
            expiry = Move(status, "EXPIRED", "platform_ops")
            if to == "EXPIRED":
                return expiry
            raise TransitionRejected(Reason.EXPIRED, expiry)
        if to == "EXPIRED":  # EXPIRED is reached only by expiry; revoke is the cancel
            raise TransitionRejected(Reason.NOT_EXPIRED)

    allowed_actor = _ALLOWED.get((status, to))
    if allowed_actor is None:
        raise TransitionRejected(Reason.NOT_ALLOWED)
    if actor != allowed_actor:
        raise TransitionRejected(Reason.WRONG_ACTOR)

    if (status, to) == ("FULFILLING", "REVOKED"):
        if shipped is None:
            # A FULFILLING mandate always has an order; None is a caller bug.
            raise ValueError("shipped must be given for FULFILLING -> REVOKED")
        if shipped:  # §4: after shipment, revocation is rejected
            raise TransitionRejected(Reason.ALREADY_SHIPPED)

    return Move(status, to, actor)
