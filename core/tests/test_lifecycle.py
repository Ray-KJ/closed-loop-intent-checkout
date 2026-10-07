"""The lifecycle transition function (contracts §4, D16).

Every rejection test asserts the specific reason with ==, and the move it carries: an
expiry rejection carries status -> EXPIRED by platform_ops, every other one carries none.
The expected table is written out here, never read from the module, so a wrong table in
the module cannot pass its own tests.
"""

from datetime import UTC, datetime, timedelta

import pytest

from core import checkout_gate, lifecycle
from core.lifecycle import Reason, TransitionRejected, check_transition

ALL_STATES = [
    "DRAFT",
    "REGISTERED",
    "APPROVED",
    "FULFILLING",
    "COMPLETED",
    "COMPLETED_WITH_EXCEPTIONS",
    "FAILED",
    "REVOKED",
    "EXPIRED",
]
NON_TERMINAL = ["DRAFT", "REGISTERED", "APPROVED", "FULFILLING"]
TERMINAL = ["COMPLETED", "COMPLETED_WITH_EXCEPTIONS", "FAILED", "REVOKED", "EXPIRED"]
CAN_EXPIRE = ["DRAFT", "REGISTERED", "APPROVED"]  # not FULFILLING (Q5, C12)

# §4 without the creation row, written out literally: (from, to, actor).
ALLOWED = [
    ("DRAFT", "REGISTERED", "user"),
    ("REGISTERED", "APPROVED", "user"),
    ("APPROVED", "FULFILLING", "platform_ops"),
    ("FULFILLING", "COMPLETED", "platform_ops"),
    ("FULFILLING", "COMPLETED_WITH_EXCEPTIONS", "platform_ops"),
    ("FULFILLING", "FAILED", "platform_ops"),
    ("DRAFT", "REVOKED", "user"),
    ("REGISTERED", "REVOKED", "user"),
    ("APPROVED", "REVOKED", "user"),
    ("FULFILLING", "REVOKED", "user"),
    ("DRAFT", "EXPIRED", "platform_ops"),
    ("REGISTERED", "EXPIRED", "platform_ops"),
    ("APPROVED", "EXPIRED", "platform_ops"),
]
ALLOWED_PAIRS = {(s, t) for s, t, _ in ALLOWED}

UNLISTED = [
    (s, t)
    for s in NON_TERMINAL
    for t in ALL_STATES
    if (s, t) not in ALLOWED_PAIRS and not (s in CAN_EXPIRE and t == "EXPIRED")
]

EXPIRES_AT = "2026-10-11T08:00:00Z"
DEADLINE = datetime(2026, 10, 11, 8, 0, 0, tzinfo=UTC)
BEFORE = DEADLINE - timedelta(seconds=1)
AFTER = DEADLINE + timedelta(seconds=1)


def transition(status, to, actor, *, expires_at=EXPIRES_AT, now=BEFORE, shipped=None):
    return check_transition(
        status, to, actor=actor, expires_at=expires_at, now=now, shipped=shipped
    )


def rejection_of(status, to, actor, **kwargs):
    """Run a transition that must be rejected; return (reason, move)."""
    with pytest.raises(TransitionRejected) as exc:
        transition(status, to, actor, **kwargs)
    return exc.value.reason, exc.value.move


# --- Required ---


@pytest.mark.parametrize("status, to, actor", ALLOWED)
def test_allowed_transitions_succeed(status, to, actor):
    now = DEADLINE if to == "EXPIRED" else BEFORE
    assert transition(status, to, actor, now=now, shipped=False) == (status, to, actor)


def test_unlisted_pair_count():
    # Pins the brief's count under the Q5 default, so a typo in the lists above shows up.
    assert len(ALLOWED) == 13
    assert len(UNLISTED) == 23


@pytest.mark.parametrize("status, to", UNLISTED)
def test_unlisted_pairs_are_rejected(status, to):
    assert rejection_of(status, to, "user") == (Reason.NOT_ALLOWED, None)


@pytest.mark.parametrize("to", ALL_STATES)
@pytest.mark.parametrize("status", TERMINAL)
def test_terminal_states_accept_no_transition(status, to):
    # `now` is past expires_at: a terminal mandate never becomes EXPIRED.
    assert rejection_of(status, to, "platform_ops", now=AFTER) == (Reason.TERMINAL_STATE, None)


@pytest.mark.parametrize("now", [DEADLINE, AFTER], ids=["at", "after"])
@pytest.mark.parametrize("to", ALL_STATES)
@pytest.mark.parametrize("status", CAN_EXPIRE)
def test_expired_mandate_moves_to_expired(status, to, now):
    expiry = (status, "EXPIRED", "platform_ops")
    if to == "EXPIRED":
        assert transition(status, to, "platform_ops", now=now) == expiry
    else:
        # Requested by the user; the expiry move is still logged as platform_ops.
        assert rejection_of(status, to, "user", now=now) == (Reason.EXPIRED, expiry)


def test_revoke_after_expiry_reports_expired():
    # Q1: a rejection, not a REVOKED; the user's goal (no payment) still holds (C13).
    assert rejection_of("APPROVED", "REVOKED", "user", now=AFTER) == (
        Reason.EXPIRED,
        ("APPROVED", "EXPIRED", "platform_ops"),
    )


@pytest.mark.parametrize(
    "status, to, actor",
    [
        ("BOGUS", "REGISTERED", "user"),
        ("DRAFT", "BOGUS", "user"),
        ("DRAFT", "REGISTERED", "bogus"),
    ],
    ids=["status", "to", "actor"],
)
def test_unknown_status_raises_value_error(status, to, actor):
    with pytest.raises(ValueError):
        transition(status, to, actor)


# --- Supporting ---


@pytest.mark.parametrize("status", CAN_EXPIRE)
def test_requesting_expired_before_expiry_is_rejected(status):
    assert rejection_of(status, "EXPIRED", "platform_ops") == (Reason.NOT_EXPIRED, None)


@pytest.mark.parametrize(
    "status, to, actor",
    [
        ("DRAFT", "REGISTERED", "platform_ops"),
        ("APPROVED", "FULFILLING", "user"),
        ("FULFILLING", "COMPLETED", "user"),
        ("APPROVED", "REVOKED", "agent"),
    ],
)
def test_wrong_actor_is_rejected(status, to, actor):
    assert rejection_of(status, to, actor) == (Reason.WRONG_ACTOR, None)


def test_revoke_after_shipment_is_rejected():
    assert rejection_of("FULFILLING", "REVOKED", "user", shipped=True) == (
        Reason.ALREADY_SHIPPED,
        None,
    )
    with pytest.raises(ValueError):
        transition("FULFILLING", "REVOKED", "user", shipped=None)


@pytest.mark.parametrize(
    "expires_at",
    [
        "2026-10-11T08:00:00+00:00",
        "2026-10-11T08:00:00.000Z",
        "2026-10-11T08:00:00",
        "2026-10-11 08:00:00Z",
        "2026-02-30T08:00:00Z",
        "2026-10-11T08:00:00Z\n",
        None,
    ],
)
def test_invalid_expires_at_is_rejected(expires_at):
    assert rejection_of("APPROVED", "REVOKED", "user", expires_at=expires_at) == (
        Reason.INVALID_EXPIRES_AT,
        None,
    )


@pytest.mark.parametrize(
    "status, to, actor",
    [
        ("DRAFT", "REGISTERED", "user"),
        # Neither compares `now` with the deadline (FULFILLING does not expire; terminal
        # is checked first), so only the explicit check can raise TypeError here.
        ("FULFILLING", "COMPLETED", "platform_ops"),
        ("COMPLETED", "REVOKED", "user"),
    ],
    ids=["expiring", "fulfilling", "terminal"],
)
def test_naive_now_is_a_programming_error(status, to, actor):
    with pytest.raises(TypeError):
        transition(status, to, actor, now=datetime(2026, 10, 10, 8, 0, 0))


def test_fulfilling_does_not_expire():
    assert transition("FULFILLING", "COMPLETED", "platform_ops", now=AFTER) == (
        "FULFILLING",
        "COMPLETED",
        "platform_ops",
    )
    assert rejection_of("FULFILLING", "EXPIRED", "platform_ops", now=AFTER) == (
        Reason.NOT_ALLOWED,
        None,
    )


def test_states_match_the_contract():
    assert lifecycle.STATES == set(ALL_STATES)
    assert lifecycle.TERMINAL_STATES is checkout_gate.TERMINAL_STATES


def test_reasons_are_exactly_the_brief_list():
    assert {r.value for r in Reason} == {
        "terminal_state",
        "invalid_expires_at",
        "expired",
        "not_expired",
        "not_allowed",
        "wrong_actor",
        "already_shipped",
    }
