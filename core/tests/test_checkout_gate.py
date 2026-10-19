"""The checkout gate (contracts §2-§4, D14, D16).

Every rejection test asserts the specific reason, not only that checkout was rejected:
otherwise a test could pass because an earlier rule fired, and prove nothing. Each test
starts from one valid autonomous checkout and changes one thing.
"""

import copy
from datetime import UTC, datetime, timedelta

import pytest

from core.canonical import canonical_hash
from core.checkout_gate import CheckoutRejected, Reason, check_checkout

# The §2 example cart and its known hash, the same vector test_canonical.py checks against
# a hash computed outside Python. It is the stored hash here, so these tests do not check
# the helper against itself.
CART = {
    "intent_id": "int_7f3a",
    "seller_id": "sel_03",
    "items": [
        {
            "slot": "slot1",
            "variant_id": "var_0525500003_M",
            "product_id": "prd_0525500",
            "qty": 1,
            "unit_price": 4999,
        }
    ],
    "total": 4999,
    "currency": "SGD",
}
CART_HASH = "sha256:c99a2cc9be87064e560e49e007026819bca8bbb934cf74fa50299138e2ce60b9"

MANDATE = {
    "intent_id": "int_7f3a",
    "mode": "autonomous",
    "status": "APPROVED",
    "expires_at": "2026-10-11T08:00:00Z",
    "checkout_hash": CART_HASH,
}
EXPIRES_AT = datetime(2026, 10, 11, 8, 0, 0, tzinfo=UTC)

VERDICT = {
    "intent_id": "int_7f3a",
    "cart_hash": CART_HASH,
    "overall": "pass",
    "constraints": [],
    "checked_at": "2026-10-10T08:02:11Z",
}

NOW = datetime(2026, 10, 10, 8, 2, 12, tzinfo=UTC)

_DEFAULT = object()


def reason_of(mandate=None, cart=None, verdict=_DEFAULT, now=NOW):
    """Run the gate with the valid defaults, overridden as given; return the Reason."""
    with pytest.raises(CheckoutRejected) as exc:
        check_checkout(
            mandate if mandate is not None else MANDATE,
            cart if cart is not None else CART,
            VERDICT if verdict is _DEFAULT else verdict,
            now=now,
        )
    return exc.value.reason


def outcome_of(mandate=None, cart=None, verdict=_DEFAULT, approval=None, now=NOW):
    """Run the gate and return the Reason it rejected with, or None if it allowed checkout,
    so a missing rejection fails on the rule's own message instead of on `pytest.raises`."""
    try:
        check_checkout(
            mandate if mandate is not None else MANDATE,
            cart if cart is not None else CART,
            VERDICT if verdict is _DEFAULT else verdict,
            now=now,
            approval=approval,
        )
    except CheckoutRejected as e:
        return e.reason
    return None


CONFIRM = {**MANDATE, "mode": "confirm"}
APPROVAL = {"intent_id": "int_7f3a", "cart_hash": CART_HASH, "credential_id": "cred"}


# --- Required ---


def test_rejects_cart_hash_mismatch():
    cart = copy.deepcopy(CART)
    cart["items"][0]["unit_price"] = 4998
    assert reason_of(cart=cart) == Reason.CART_HASH_MISMATCH


@pytest.mark.parametrize(
    "status", ["COMPLETED", "COMPLETED_WITH_EXCEPTIONS", "FAILED", "REVOKED", "EXPIRED"]
)
def test_terminal_states_accept_no_payment(status):
    assert reason_of(mandate={**MANDATE, "status": status}) == Reason.TERMINAL_STATE


@pytest.mark.parametrize(
    "verdict, reason",
    [
        ({**VERDICT, "overall": "fail"}, Reason.VERDICT_NOT_PASS),
        ({**VERDICT, "overall": "exception"}, Reason.VERDICT_NOT_PASS),
        (None, Reason.VERDICT_MISSING),
    ],
    ids=["fail", "exception", "no_verdict"],
)
def test_autonomous_rejects_unless_pass(verdict, reason):
    assert reason_of(verdict=verdict) == reason


# --- Confirm mode: the approval record and the verdict ---


def test_gate_confirm_without_approval_is_rejected():
    assert outcome_of(mandate=CONFIRM, approval=APPROVAL) is None, "valid confirm case rejected"
    got = outcome_of(mandate=CONFIRM, approval=None)
    assert got == Reason.NO_CART_APPROVAL, (
        f"confirm_needs_approval: confirm checkout allowed without an approval record (got {got})"
    )


def test_gate_confirm_approval_for_another_cart_is_rejected():
    assert outcome_of(mandate=CONFIRM, approval=APPROVAL) is None, "valid confirm case rejected"
    cases = {
        "another cart_hash": {**APPROVAL, "cart_hash": "sha256:" + "0" * 64},
        "another intent_id": {**APPROVAL, "intent_id": "int_0000"},
    }
    for name, approval in cases.items():
        got = outcome_of(mandate=CONFIRM, approval=approval)
        assert got == Reason.APPROVAL_NOT_FOR_THIS_CART, (
            f"approval_for_this_cart: an approval for another cart was accepted ({name}, got {got})"
        )


def test_gate_confirm_refuses_a_verdict_that_is_not_pass_or_exception():
    assert outcome_of(mandate=CONFIRM, approval=APPROVAL) is None, "valid confirm case rejected"
    for overall in ("fail", "bogus"):
        verdict = {**VERDICT, "overall": overall}
        got = outcome_of(mandate=CONFIRM, approval=APPROVAL, verdict=verdict)
        assert got == Reason.VERDICT_FAIL, (
            "confirm_refuses_fail: a confirm checkout went ahead on a verdict that is not pass "
            f"or exception ({overall!r}, got {got})"
        )
    autonomous = outcome_of(verdict={**VERDICT, "overall": "exception"})
    assert autonomous == Reason.VERDICT_NOT_PASS, f"autonomous exception gave {autonomous}"


def test_gate_allows_a_confirm_cart_with_approval_and_pass_or_exception():
    for overall in ("pass", "exception"):
        verdict = {**VERDICT, "overall": overall}
        got = outcome_of(mandate=CONFIRM, approval=APPROVAL, verdict=verdict)
        assert got is None, f"confirm with approval and {overall!r} was rejected: {got}"


# --- Supporting ---


def test_allows_valid_autonomous_checkout():
    assert check_checkout(MANDATE, CART, VERDICT, now=NOW) is None


def test_rejects_fulfilling_as_already_fulfilling():
    mandate = {**MANDATE, "status": "FULFILLING"}
    assert reason_of(mandate=mandate) == Reason.ALREADY_FULFILLING


@pytest.mark.parametrize("status", ["DRAFT", "REGISTERED"])
def test_rejects_not_approved_states(status):
    assert reason_of(mandate={**MANDATE, "status": status}) == Reason.NOT_APPROVED


@pytest.mark.parametrize(
    "now", [EXPIRES_AT, EXPIRES_AT + timedelta(seconds=1)], ids=["at", "after"]
)
def test_rejects_expired_but_still_approved(now):
    assert reason_of(now=now) == Reason.EXPIRED


def test_rejects_pass_verdict_for_another_cart():
    # A pass verdict for a cart from another seller; the cart being paid for is unchanged.
    other_cart_hash = canonical_hash({**CART, "seller_id": "sel_04"})
    assert other_cart_hash != CART_HASH
    verdict = {**VERDICT, "cart_hash": other_cart_hash}
    assert reason_of(verdict=verdict) == Reason.VERDICT_NOT_FOR_THIS_CART


def test_rejects_unknown_mode():
    assert reason_of(mandate={**MANDATE, "mode": "manual"}) == Reason.UNKNOWN_MODE


# --- The remaining reasons and rules ---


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
def test_rejects_invalid_expires_at(expires_at):
    mandate = {**MANDATE, "expires_at": expires_at}
    assert reason_of(mandate=mandate) == Reason.INVALID_EXPIRES_AT


def test_rejects_missing_checkout_hash():
    mandate = {**MANDATE, "checkout_hash": None}
    assert reason_of(mandate=mandate) == Reason.NO_CHECKOUT_HASH


def test_rejects_pass_verdict_for_another_intent():
    verdict = {**VERDICT, "intent_id": "int_0000"}
    assert reason_of(verdict=verdict) == Reason.VERDICT_NOT_FOR_THIS_CART


def test_naive_now_is_a_programming_error():
    with pytest.raises(TypeError):
        check_checkout(MANDATE, CART, VERDICT, now=datetime(2026, 10, 10, 8, 2, 12))


def test_unknown_status_is_a_programming_error():
    with pytest.raises(ValueError):
        check_checkout({**MANDATE, "status": "BOGUS"}, CART, VERDICT, now=NOW)


@pytest.mark.parametrize(
    "change, reason",
    [
        ({"status": "REVOKED"}, Reason.TERMINAL_STATE),
        ({"expires_at": "2026-10-10T08:00:00Z"}, Reason.EXPIRED),
        ({"checkout_hash": None}, Reason.NO_CHECKOUT_HASH),
    ],
    ids=["terminal", "expired", "no_hash"],
)
def test_state_expiry_and_hash_beat_confirm_mode(change, reason):
    # Confirm mode reports the more basic reason, and never gets as far as "allowed".
    mandate = {**MANDATE, "mode": "confirm", **change}
    assert reason_of(mandate=mandate) == reason


def test_reasons_are_exactly_the_brief_list():
    assert {r.value for r in Reason} == {
        "terminal_state",
        "already_fulfilling",
        "not_approved",
        "invalid_expires_at",
        "expired",
        "no_checkout_hash",
        "cart_hash_mismatch",
        "no_cart_approval",
        "approval_not_for_this_cart",
        "unknown_mode",
        "verdict_missing",
        "verdict_not_for_this_cart",
        "verdict_not_pass",
        "verdict_fail",
        "out_of_stock",
        "no_cart",
    }
