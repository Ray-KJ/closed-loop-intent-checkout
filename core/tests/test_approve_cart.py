"""POST /intents/{id}/approve-cart over HTTP (contracts §4, §5, §8, D14, D23, D39).

Every test builds its own confirm-mode mandate, catalog rows, funds and passkey, and first
asserts the starting state (funds, no order, status). Tests that expect an early refusal send
a garbage assertion, so a missing early rule shows as a 422 from the passkey check instead of
the named 409. A rule's failing assert carries the rule's name.
"""

import threading

from checkout_helpers import (
    AFTER_EXPIRY,
    GARBAGE,
    approval_body,
    as_user,
    connect,
    count,
    enrolled_actor,
    fund_user,
    insert_unchecked_cart,
    rid,
    scenario,
    status_of,
)
from conftest import T0

from core import payment


def _approve(api, user_id: str, intent_id: str, body: dict, key: str | None = None):
    headers = as_user(user_id)
    if key is not None:
        headers["Idempotency-Key"] = key
    return api.post(f"/intents/{intent_id}/approve-cart", headers=headers, json=body)


def _refused(status: int, reason: str) -> tuple:
    return (status, {"detail": {"reasons": [reason]}})


def _answer(r) -> tuple:
    """Status and body; a body that is not JSON (a crash's 500) comes back as its text, so a
    rule's own assert message is reached instead of a decoding error."""
    try:
        return (r.status_code, r.json())
    except ValueError:
        return (r.status_code, r.text)


def _confirm(api, url, fresh_user, **kwargs):
    """An enrolled user and their confirm-mode mandate with a recorded cart."""
    actor = enrolled_actor(api, fresh_user)
    s = scenario(url, fresh_user, user_id=actor.user_id, mode="confirm", **kwargs)
    return actor, s


def _starting_state(url, s, funds: int) -> None:
    with connect(url) as conn:
        assert payment.wallet_balance(conn, s.user_id) == funds
        assert count(conn, "orders", "intent_id", s.intent_id) == 0
        assert count(conn, "approvals", "intent_id", s.intent_id) == 0
        assert status_of(conn, s.intent_id) == "APPROVED"


def test_approve_cart_pays_and_returns_the_order(api, test_database_url, fresh_user):
    actor, s = _confirm(api, test_database_url, fresh_user, funds=20000)
    _starting_state(test_database_url, s, 20000)
    body = approval_body(actor, s.cart_hash)
    with connect(test_database_url) as conn:
        before = conn.execute(
            "SELECT checkout_hash FROM mandates WHERE intent_id = %s", [s.intent_id]
        ).fetchone()
    assert before == (None,), "the mandate's checkout_hash must be null before the call"

    r = _approve(api, s.user_id, s.intent_id, body)

    assert r.status_code == 200, r.text
    out = r.json()
    assert set(out) == {"intent_id", "status", "order_id"}
    assert out["intent_id"] == s.intent_id and out["status"] == "FULFILLING"
    assert out["order_id"].startswith("ord_")
    with connect(test_database_url) as conn:
        approval = conn.execute(
            "SELECT cart_hash, credential_id, assertion, approved_at FROM approvals"
            " WHERE intent_id = %s",
            [s.intent_id],
        ).fetchone()
        assert approval[0] == s.cart_hash
        assert approval[1] == actor.credential_id
        raw = {k: body[k] for k in ("authenticator_data", "client_data_json", "signature")}
        assert approval[2] == raw
        assert approval[3] == T0
        stored = conn.execute(
            "SELECT checkout_hash, status FROM mandates WHERE intent_id = %s", [s.intent_id]
        ).fetchone()
        assert stored == (s.cart_hash, "FULFILLING"), (
            "approve_stores_checkout_hash: the mandate's checkout_hash was not written"
            f" by approve-cart (got {stored})"
        )
        assert payment.wallet_balance(conn, s.user_id) == 20000 - 5000
        assert count(conn, "orders", "order_id", out["order_id"]) == 1


def test_approve_cart_refuses_an_autonomous_mandate(api, test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, mode="autonomous")
    _starting_state(test_database_url, s, 50000)

    r = _approve(api, s.user_id, s.intent_id, GARBAGE)

    assert _answer(r) == _refused(409, "not_allowed"), (
        f"approve_confirm_only: autonomous mandate reached the passkey check ({r.text})"
    )


def test_approve_cart_on_a_finished_mandate_is_terminal_state(api, test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, mode="confirm")
    with connect(test_database_url) as conn:
        conn.execute("UPDATE mandates SET status = 'REVOKED' WHERE intent_id = %s", [s.intent_id])
        assert status_of(conn, s.intent_id) == "REVOKED"

    r = _approve(api, s.user_id, s.intent_id, GARBAGE)

    assert _answer(r) == _refused(409, "terminal_state"), r.text


def test_approve_cart_on_an_expired_mandate_moves_it_to_expired(
    api, clock, test_database_url, fresh_user
):
    s = scenario(test_database_url, fresh_user, mode="confirm")
    _starting_state(test_database_url, s, 50000)
    clock.now = AFTER_EXPIRY

    r = _approve(api, s.user_id, s.intent_id, GARBAGE)

    assert _answer(r) == _refused(409, "expired"), r.text
    with connect(test_database_url) as conn:
        assert status_of(conn, s.intent_id) == "EXPIRED", (
            "persist_expiry_on_checkout: expired mandate was not moved to EXPIRED"
        )
        assert count(conn, "mandate_log", "intent_id", s.intent_id) == 1


def test_approve_cart_without_a_cart_is_no_cart(api, test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, mode="confirm", recorded=False)
    _starting_state(test_database_url, s, 50000)

    r = _approve(api, s.user_id, s.intent_id, GARBAGE)

    assert _answer(r) == _refused(409, "no_cart"), (
        f"approve_needs_cart: approve-cart with no cart was not no_cart ({r.text})"
    )


def test_approve_cart_on_an_unchecked_cart_is_no_cart(api, test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, mode="confirm", recorded=False)
    with connect(test_database_url) as conn:
        insert_unchecked_cart(conn, s)
        verdict = conn.execute(
            "SELECT verdict FROM carts WHERE intent_id = %s", [s.intent_id]
        ).fetchone()[0]
        assert verdict is None
    _starting_state(test_database_url, s, 50000)

    r = _approve(api, s.user_id, s.intent_id, GARBAGE)

    assert _answer(r) == _refused(409, "no_cart"), (
        f"approve_needs_verdict: approve-cart on an unchecked cart was not no_cart ({r.text})"
    )


def test_approve_cart_refuses_a_failed_verdict(api, test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, mode="confirm", overall="fail")
    _starting_state(test_database_url, s, 50000)

    r = _approve(api, s.user_id, s.intent_id, GARBAGE)

    assert _answer(r) == _refused(409, "verdict_fail"), (
        f"approve_refuses_fail: failed verdict reached the passkey check ({r.text})"
    )


def test_approve_cart_rejects_an_assertion_over_the_wrong_challenge(
    api, test_database_url, fresh_user
):
    actor, s = _confirm(api, test_database_url, fresh_user, funds=20000)
    _starting_state(test_database_url, s, 20000)
    text_form = actor.sign(s.cart_hash.encode())

    r = _approve(api, s.user_id, s.intent_id, text_form)

    assert _answer(r) == _refused(422, "verification_failed"), (
        f"approve_verifies_passkey: an assertion over the wrong challenge paid ({r.text})"
    )
    _starting_state(test_database_url, s, 20000)


def test_approve_cart_with_another_users_passkey_is_wrong_user(api, test_database_url, fresh_user):
    actor, s = _confirm(api, test_database_url, fresh_user, funds=20000)
    other = enrolled_actor(api, fresh_user)
    _starting_state(test_database_url, s, 20000)
    body = approval_body(other, s.cart_hash)

    r = _approve(api, s.user_id, s.intent_id, body)

    assert _answer(r) == _refused(422, "wrong_user"), r.text
    _starting_state(test_database_url, s, 20000)


def test_approve_cart_stores_the_credential_id_unpadded(api, test_database_url, fresh_user):
    actor, s = _confirm(api, test_database_url, fresh_user, funds=20000)
    padded = actor.credential_id + "=" * (-len(actor.credential_id) % 4)
    assert padded != actor.credential_id, "the enrolled id must need padding for this test"
    _starting_state(test_database_url, s, 20000)
    body = {**approval_body(actor, s.cart_hash), "credential_id": padded}

    r = _approve(api, s.user_id, s.intent_id, body)

    assert r.status_code == 200, r.text
    with connect(test_database_url) as conn:
        stored = conn.execute(
            "SELECT credential_id FROM approvals WHERE intent_id = %s", [s.intent_id]
        ).fetchone()[0]
    assert stored == actor.credential_id, (
        f"credential_id_normalised: the stored credential id kept its padding (got {stored!r})"
    )


def test_approve_cart_catches_a_price_rise_since_the_check(api, test_database_url, fresh_user):
    actor, s = _confirm(api, test_database_url, fresh_user, funds=20000)
    _starting_state(test_database_url, s, 20000)
    with connect(test_database_url) as conn:
        conn.execute(
            "UPDATE variants SET price = 5500 WHERE variant_id = %s", [s.variants[0]["variant_id"]]
        )
        assert conn.execute(
            "SELECT price FROM variants WHERE variant_id = %s", [s.variants[0]["variant_id"]]
        ).fetchone() == (5500,)

    r = _approve(api, s.user_id, s.intent_id, approval_body(actor, s.cart_hash))

    assert _answer(r) == _refused(409, "cart_changed"), r.text
    _starting_state(test_database_url, s, 20000)


def test_approve_cart_with_too_little_funds_keeps_the_cart_approvable(
    api, test_database_url, fresh_user
):
    actor, s = _confirm(api, test_database_url, fresh_user, funds=1000)
    _starting_state(test_database_url, s, 1000)

    r = _approve(api, s.user_id, s.intent_id, approval_body(actor, s.cart_hash))

    assert _answer(r) == _refused(409, "insufficient_funds"), r.text
    _starting_state(test_database_url, s, 1000)

    # Core has no top-up route yet, so the wallet is topped up through the payment module.
    fund_user(test_database_url, s.user_id, 20000)
    r = _approve(api, s.user_id, s.intent_id, approval_body(actor, s.cart_hash))

    assert r.status_code == 200, r.text
    with connect(test_database_url) as conn:
        assert payment.wallet_balance(conn, s.user_id) == 1000 + 20000 - 5000


def test_approve_cart_on_another_users_mandate_is_not_found(api, test_database_url, fresh_user):
    actor, s = _confirm(api, test_database_url, fresh_user)
    stranger = enrolled_actor(api, fresh_user)
    _starting_state(test_database_url, s, 50000)
    body = approval_body(stranger, s.cart_hash)

    foreign = _approve(api, stranger.user_id, s.intent_id, body)
    missing = _approve(api, stranger.user_id, "int_does_not_exist", body)

    assert _answer(foreign) == _refused(404, "not_found"), foreign.text
    assert _answer(missing) == _answer(foreign)
    _starting_state(test_database_url, s, 50000)


def test_approve_cart_replays_the_first_response_for_the_same_key(
    api, test_database_url, fresh_user
):
    actor, s = _confirm(api, test_database_url, fresh_user, funds=20000)
    _starting_state(test_database_url, s, 20000)
    body = approval_body(actor, s.cart_hash)
    key = rid("key-")

    first = _approve(api, s.user_id, s.intent_id, body, key)
    assert first.status_code == 200, first.text
    with connect(test_database_url) as conn:
        assert count(conn, "orders", "intent_id", s.intent_id) == 1
    second = _approve(api, s.user_id, s.intent_id, body, key)

    assert _answer(second) == _answer(first), (
        f"replay_returns_first: a replayed key did not return the first response ({second.text})"
    )
    with connect(test_database_url) as conn:
        assert count(conn, "orders", "intent_id", s.intent_id) == 1
        assert count(conn, "escrow_holds", "buyer_user_id", s.user_id) == 1
        assert payment.wallet_balance(conn, s.user_id) == 20000 - 5000


def test_approve_cart_same_key_different_request_is_key_reused(api, test_database_url, fresh_user):
    actor, s = _confirm(api, test_database_url, fresh_user, funds=20000)
    _starting_state(test_database_url, s, 20000)
    key = rid("key-")
    first = _approve(api, s.user_id, s.intent_id, approval_body(actor, s.cart_hash), key)
    assert first.status_code == 200, first.text

    second = _approve(api, s.user_id, s.intent_id, approval_body(actor, s.cart_hash), key)

    assert _answer(second) == _refused(409, "idempotency_key_reused"), (
        f"replay_same_request: a different request under a used key was answered ({second.text})"
    )
    with connect(test_database_url) as conn:
        assert count(conn, "orders", "intent_id", s.intent_id) == 1
        assert payment.wallet_balance(conn, s.user_id) == 20000 - 5000


def test_idempotency_key_belongs_to_the_caller(api, test_database_url, fresh_user):
    a, sa = _confirm(api, test_database_url, fresh_user, funds=20000)
    b, sb = _confirm(api, test_database_url, fresh_user, funds=20000)
    _starting_state(test_database_url, sa, 20000)
    _starting_state(test_database_url, sb, 20000)
    key = rid("key-")
    first = _approve(api, sa.user_id, sa.intent_id, approval_body(a, sa.cart_hash), key)
    assert first.status_code == 200, first.text

    second = _approve(api, sb.user_id, sb.intent_id, approval_body(b, sb.cart_hash), key)

    assert second.status_code == 200, (
        f"key_scoped_to_caller: another user's key blocked this user ({second.text})"
    )
    assert second.json()["order_id"] != first.json()["order_id"]
    with connect(test_database_url) as conn:
        assert count(conn, "orders", "intent_id", sb.intent_id) == 1


def test_approve_cart_rejects_a_malformed_key(api, test_database_url, fresh_user):
    cases = (("a 256-character key", "a" * 256), ("an empty key", ""))
    for name, key in cases:
        actor, s = _confirm(api, test_database_url, fresh_user, funds=20000)
        _starting_state(test_database_url, s, 20000)

        r = _approve(api, s.user_id, s.intent_id, approval_body(actor, s.cart_hash), key)

        assert r.status_code == 422 and isinstance(r.json().get("detail"), list), (
            f"key_format: {name} was accepted ({r.status_code} {r.text})"
        )
        _starting_state(test_database_url, s, 20000)


def test_approve_cart_without_a_key_runs_again_and_fails_on_state(
    api, test_database_url, fresh_user
):
    actor, s = _confirm(api, test_database_url, fresh_user, funds=20000)
    _starting_state(test_database_url, s, 20000)

    first = _approve(api, s.user_id, s.intent_id, approval_body(actor, s.cart_hash))
    second = _approve(api, s.user_id, s.intent_id, approval_body(actor, s.cart_hash))

    assert first.status_code == 200, first.text
    assert _answer(second) == _refused(409, "not_allowed"), second.text
    with connect(test_database_url) as conn:
        assert count(conn, "orders", "intent_id", s.intent_id) == 1


def test_concurrent_approve_cart_with_one_key_pays_once(api, test_database_url, fresh_user):
    actor, s = _confirm(api, test_database_url, fresh_user, funds=20000)
    _starting_state(test_database_url, s, 20000)
    body = approval_body(actor, s.cart_hash)
    key = rid("key-")
    barrier = threading.Barrier(2)
    responses: list = []

    def call() -> None:
        barrier.wait(5)
        responses.append(_approve(api, s.user_id, s.intent_id, body, key))

    threads = [threading.Thread(target=call) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15)

    assert len(responses) == 2, "both requests must complete"
    assert [r.status_code for r in responses] == [200, 200], [r.text for r in responses]
    assert responses[0].json() == responses[1].json()
    with connect(test_database_url) as conn:
        assert count(conn, "orders", "intent_id", s.intent_id) == 1
        assert payment.wallet_balance(conn, s.user_id) == 20000 - 5000
