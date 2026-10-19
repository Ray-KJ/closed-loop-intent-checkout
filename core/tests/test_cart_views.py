"""The cart fields of GET /intents/{id}: latest cart, verdict, order id and the approval
options (contracts §5)."""

from checkout_helpers import (
    AFTER_EXPIRY,
    as_user,
    challenge_of,
    connect,
    enrolled_actor,
    insert_unchecked_cart,
    record,
    scenario,
)
from conftest import T0
from psycopg.types.json import Jsonb
from softauthn import b64url, b64url_decode

from core.checkout import checkout


def _detail(api, user_id: str, intent_id: str) -> dict:
    r = api.get(f"/intents/{intent_id}", headers=as_user(user_id))
    assert r.status_code == 200, r.text
    return r.json()


def test_detail_shows_the_latest_cart_its_verdict_and_the_order(api, test_database_url, fresh_user):
    s = scenario(test_database_url, fresh_user, prices=(5000,), funds=20000)
    older = {"cart": s.cart, "verdict": s.verdict}
    with connect(test_database_url) as conn:
        newer_items = [{**s.items[0], "qty": 2}]
        cart, _, verdict = record(conn, s.intent_id, newer_items)
    assert cart != older["cart"], "the two carts must differ"
    before = _detail(api, s.user_id, s.intent_id)
    assert before["order_id"] is None

    assert before["latest_cart"] == cart, "latest_cart_first: detail shows an older cart"
    assert before["verdict"] == verdict

    with connect(test_database_url) as conn:
        order_id = checkout(conn, s.intent_id, now=T0)
    after = _detail(api, s.user_id, s.intent_id)
    assert after["order_id"] == order_id


def test_cart_approval_options_challenge_is_the_cart_hash_digest(
    api, test_database_url, fresh_user
):
    actor = enrolled_actor(api, fresh_user)
    s = scenario(test_database_url, fresh_user, user_id=actor.user_id, mode="confirm")

    options = _detail(api, s.user_id, s.intent_id)["cart_approval_options"]

    assert options is not None
    assert options["challenge"] == b64url(challenge_of(s.cart_hash))
    assert options["challenge"] != b64url(s.cart_hash.encode()), "the text form is not the value"
    assert [c["id"] for c in options["allowCredentials"]] == [actor.credential_id]
    body = actor.sign(b64url_decode(options["challenge"]))
    r = api.post(
        f"/intents/{s.intent_id}/approve-cart", headers=as_user(s.user_id), json=body
    )
    assert r.status_code == 200, r.text


def test_cart_approval_options_are_null_unless_the_cart_can_be_approved(
    api, clock, test_database_url, fresh_user
):
    def options_for(**kwargs):
        clock.now = kwargs.pop("now", T0)
        actor = enrolled_actor(api, fresh_user)
        s = scenario(test_database_url, fresh_user, user_id=actor.user_id, **kwargs)
        return s, _detail(api, s.user_id, s.intent_id)["cart_approval_options"]

    base_s, base = options_for(mode="confirm")
    assert base is not None, "the base case must have options"

    cases = {}
    _, cases["opts_confirm_only: options shown for an autonomous mandate"] = options_for(
        mode="autonomous"
    )
    _, cases["opts_approved_only: options shown for a mandate that is not APPROVED"] = options_for(
        mode="confirm", status="REGISTERED"
    )
    _, cases["opts_not_expired: options shown for an expired mandate"] = options_for(
        mode="confirm", now=AFTER_EXPIRY
    )
    _, cases["opts_verdict_not_fail: options shown for a failed verdict"] = options_for(
        mode="confirm", overall="fail"
    )

    clock.now = T0
    actor = enrolled_actor(api, fresh_user)
    unchecked = scenario(
        test_database_url, fresh_user, user_id=actor.user_id, mode="confirm", recorded=False
    )
    with connect(test_database_url) as conn:
        insert_unchecked_cart(conn, unchecked)
    cases["opts_has_verdict: options shown for a cart with no verdict"] = _detail(
        api, unchecked.user_id, unchecked.intent_id
    )["cart_approval_options"]

    actor = enrolled_actor(api, fresh_user)
    approved = scenario(test_database_url, fresh_user, user_id=actor.user_id, mode="confirm")
    with connect(test_database_url) as conn:
        conn.execute(
            "INSERT INTO approvals (intent_id, cart_hash, credential_id, assertion, approved_at)"
            " VALUES (%s, %s, 'cred', %s, %s)",
            [approved.intent_id, approved.cart_hash, Jsonb({}), T0],
        )
    cases["opts_no_approval_yet: options shown for a cart already approved"] = _detail(
        api, approved.user_id, approved.intent_id
    )["cart_approval_options"]

    for message, options in cases.items():
        assert options is None, message
