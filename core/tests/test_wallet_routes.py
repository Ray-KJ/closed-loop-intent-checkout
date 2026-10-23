"""GET /wallet and POST /wallet/demo-funds over HTTP (contracts §5 "Wallet", "Idempotency",
§6, D12, D38, C26, C30).

Every test uses fresh users and first asserts its starting state (balance, entries), so it
can't pass on leftovers. A rule's failing assert carries the rule's name.
"""

import re
import time

from checkout_helpers import (
    approval_body,
    as_user,
    connect,
    enrolled_actor,
    fund,
    rid,
    scenario,
)
from order_helpers import (
    Call,
    answer,
    balance_of,
    held_lock,
    paid,
    refused,
    wallet_entries,
)

from core import payment

_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
_LOCK_WALLET = "SELECT user_id FROM wallets WHERE user_id = %s FOR UPDATE"


def _demo(api, user_id: str, body: object, key: str | None = None):
    headers = as_user(user_id)
    if key is not None:
        headers["Idempotency-Key"] = key
    return api.post("/wallet/demo-funds", headers=headers, json=body)


def _wallet(api, user_id: str) -> tuple:
    return answer(api.get("/wallet", headers=as_user(user_id)))


def _seed_transfers(url: str, user_id: str) -> int:
    """How many seed transfers credited the user's wallet."""
    with connect(url) as conn:
        return conn.execute(
            "SELECT count(*) FROM ledger_entries e JOIN ledger_transfers t"
            " ON t.transfer_id = e.transfer_id WHERE e.account = %s AND t.kind = 'seed'",
            [payment.wallet_account(user_id)],
        ).fetchone()[0]


def _empty(url: str, user_id: str) -> None:
    assert balance_of(url, user_id) == 0
    assert wallet_entries(url, user_id) == 0


def test_wallet_of_a_new_user_is_empty(api, test_database_url, fresh_user):
    user_id = fresh_user()
    with connect(test_database_url) as conn:
        row = conn.execute("SELECT 1 FROM wallets WHERE user_id = %s", [user_id]).fetchone()
    assert row is None, "a fresh user must have no wallet row"

    assert _wallet(api, user_id) == (200, {"balance": 0, "escrow_held": 0, "entries": []})


def test_wallet_sums_and_lists_only_the_callers_entries_newest_first(
    api, test_database_url, fresh_user
):
    a, b = fresh_user(), fresh_user()
    _empty(test_database_url, a)
    _empty(test_database_url, b)
    with connect(test_database_url) as conn:
        for cents in (1000, 2500, 400):
            fund(conn, a, cents)
        fund(conn, b, 700)

    status, body = _wallet(api, a)

    assert status == 200, body
    assert body["balance"] == 3900 == balance_of(test_database_url, a)
    accounts = [entry["account"] for entry in body["entries"]]
    assert accounts == [f"wallet:{a}"] * 3, (
        f"entries_own_wallet: the entries are not exactly the caller's three (got {accounts})"
    )
    amounts = [entry["amount"] for entry in body["entries"]]
    assert amounts == [400, 2500, 1000], (
        f"entries_newest_first: the entries are not newest first (got {amounts})"
    )
    for entry in body["entries"]:
        assert entry["kind"] == "seed" and entry["order_id"] is None
        assert isinstance(entry["ref"], int) and isinstance(entry["entry_id"], int)
        assert _TIME.fullmatch(entry["at"]), entry["at"]


def test_wallet_escrow_held_is_the_callers_held_orders(api, test_database_url, fresh_user):
    a, b = fresh_user(), fresh_user()
    held = paid(test_database_url, fresh_user, user_id=a, prices=(1500,))
    settled = paid(test_database_url, fresh_user, user_id=a, prices=(700,))
    other = paid(test_database_url, fresh_user, user_id=b, prices=(3000,))
    with connect(test_database_url) as conn:
        with conn.transaction():
            payment.release(conn, settled.order_id)
        statuses = [payment.escrow_status(conn, p.order_id) for p in (held, settled, other)]
    assert statuses == ["HELD", "RELEASED", "HELD"]

    status, body = _wallet(api, a)

    assert status == 200, body
    assert body["escrow_held"] == 1500, (
        f"escrow_held: expected A's one held order of 1500, got {body['escrow_held']}"
    )


def test_demo_funds_credits_from_seed_and_returns_the_wallet(api, test_database_url, fresh_user):
    user_id = fresh_user()
    _empty(test_database_url, user_id)

    for calls, amount in enumerate((1, 100000), start=1):
        r = _demo(api, user_id, {"amount": amount})

        assert r.status_code == 200, r.text
        assert answer(r) == _wallet(api, user_id)
        ref = r.json()["entries"][0]["ref"]
        with connect(test_database_url) as conn:
            kind = conn.execute(
                "SELECT kind FROM ledger_transfers WHERE transfer_id = %s", [ref]
            ).fetchone()[0]
            legs = conn.execute(
                "SELECT account, amount FROM ledger_entries WHERE transfer_id = %s", [ref]
            ).fetchall()
        assert kind == "seed"
        assert sorted(legs) == sorted([("seed", -amount), (f"wallet:{user_id}", amount)])
        assert _seed_transfers(test_database_url, user_id) == calls
    assert balance_of(test_database_url, user_id) == 100001


def test_demo_funds_refuses_amounts_outside_1_to_100000(api, test_database_url, fresh_user):
    user_id = fresh_user()
    with connect(test_database_url) as conn:
        fund(conn, user_id, 1000)
    assert balance_of(test_database_url, user_id) == 1000
    entries = wallet_entries(test_database_url, user_id)
    cases = [
        ("demo_amount_range", {"amount": 0}),
        ("demo_amount_range", {"amount": 100001}),
        ("demo_amount_range", {"amount": -1}),
        ("demo_body_strict", {"amount": "500"}),
        ("demo_body_strict", {"amount": 1.5}),
        ("demo_body_strict", {"amount": 500, "x": 1}),
        ("a missing amount", {}),
    ]

    for rule, body in cases:
        r = _demo(api, user_id, body)

        status, out = answer(r)
        detail = out.get("detail") if isinstance(out, dict) else None
        assert status == 422 and isinstance(detail, list), (
            f"{rule}: {body} was not a validation 422 ({status} {out})"
        )
    assert balance_of(test_database_url, user_id) == 1000
    assert wallet_entries(test_database_url, user_id) == entries


def test_demo_funds_replays_the_first_response_for_the_same_key(api, test_database_url, fresh_user):
    user_id = fresh_user()
    _empty(test_database_url, user_id)
    k1, k2 = rid("key-"), rid("key-")

    first = _demo(api, user_id, {"amount": 1000}, k1)
    assert first.status_code == 200, first.text
    other = _demo(api, user_id, {"amount": 500}, k2)
    assert other.status_code == 200, other.text
    again = _demo(api, user_id, {"amount": 1000}, k1)

    assert answer(again) == answer(first), (
        f"demo_replay_returns_first: a replayed key did not return the first response"
        f" ({again.text})"
    )
    assert _seed_transfers(test_database_url, user_id) == 2
    assert balance_of(test_database_url, user_id) == 1500


def test_demo_funds_same_key_different_request_is_key_reused(api, test_database_url, fresh_user):
    user_id = fresh_user()
    _empty(test_database_url, user_id)
    key = rid("key-")
    first = _demo(api, user_id, {"amount": 1000}, key)
    assert first.status_code == 200, first.text

    second = _demo(api, user_id, {"amount": 2000}, key)

    assert answer(second) == refused(409, "idempotency_key_reused"), (
        f"demo_replay_same_request: a different request under a used key was answered"
        f" ({second.status_code} {second.text})"
    )
    assert _seed_transfers(test_database_url, user_id) == 1

    # Q3: one key space per caller, shared with /approve-cart.
    actor = enrolled_actor(api, fresh_user)
    s = scenario(test_database_url, fresh_user, user_id=actor.user_id, mode="confirm")
    approved_key = rid("key-")
    headers = {**as_user(actor.user_id), "Idempotency-Key": approved_key}
    approved = api.post(
        f"/intents/{s.intent_id}/approve-cart",
        headers=headers,
        json=approval_body(actor, s.cart_hash),
    )
    assert approved.status_code == 200, approved.text
    balance = balance_of(test_database_url, actor.user_id)
    seeds = _seed_transfers(test_database_url, actor.user_id)

    reused = _demo(api, actor.user_id, {"amount": 1000}, approved_key)

    assert answer(reused) == refused(409, "idempotency_key_reused"), reused.text
    assert balance_of(test_database_url, actor.user_id) == balance
    assert _seed_transfers(test_database_url, actor.user_id) == seeds


def test_demo_funds_key_belongs_to_the_caller(api, test_database_url, fresh_user):
    a, b = fresh_user(), fresh_user()
    _empty(test_database_url, a)
    _empty(test_database_url, b)
    key = rid("key-")
    first = _demo(api, a, {"amount": 1000}, key)
    assert first.status_code == 200, first.text

    second = _demo(api, b, {"amount": 2000}, key)

    status, body = answer(second)
    accounts = {e["account"] for e in body["entries"]} if status == 200 else None
    assert status == 200 and body["balance"] == 2000 and accounts == {f"wallet:{b}"}, (
        f"key_per_caller: another user's key decided this user's credit ({status} {body})"
    )
    assert balance_of(test_database_url, b) == 2000
    assert balance_of(test_database_url, a) == 1000


def _racing(api, url: str, user_id: str, key: str, amounts: tuple[int, int]) -> list:
    """Two demo-funds requests with one key, both started while the test holds the wallet
    lock; their answers once the lock is released."""
    with held_lock(url, _LOCK_WALLET, [user_id]):
        calls = [Call(lambda a=a: _demo(api, user_id, {"amount": a}, key)) for a in amounts]
        time.sleep(0.5)
        assert all(call.waiting() for call in calls), "a request did not wait for the wallet"
    return [answer(call.join()) for call in calls]


def test_concurrent_demo_funds_with_one_key_never_answer_500(api, test_database_url, fresh_user):
    user_id = fresh_user()
    with connect(test_database_url) as conn:
        fund(conn, user_id, 1000)
    assert _seed_transfers(test_database_url, user_id) == 1

    answers = _racing(api, test_database_url, user_id, rid("key-"), (500, 500))

    statuses = [status for status, _ in answers]
    assert statuses == [200, 200] and answers[0] == answers[1], (
        f"demo_lock_before_key: one key's two requests did not both answer the first credit"
        f" ({answers})"
    )
    assert _seed_transfers(test_database_url, user_id) == 2, (
        "demo_lock_before_key: one key credited more than once"
    )

    answers = _racing(api, test_database_url, user_id, rid("key-"), (1000, 2000))

    assert sorted(status for status, _ in answers) == [200, 409], answers
    assert refused(409, "idempotency_key_reused") in answers, answers
    assert _seed_transfers(test_database_url, user_id) == 3


def test_demo_funds_rejects_a_malformed_key(api, test_database_url, fresh_user):
    user_id = fresh_user()
    _empty(test_database_url, user_id)
    cases = (("a 256-character key", "a" * 256), ("an empty key", ""))

    for name, key in cases:
        r = _demo(api, user_id, {"amount": 1000}, key)

        status, out = answer(r)
        detail = out.get("detail") if isinstance(out, dict) else None
        assert status == 422 and isinstance(detail, list), (
            f"key_format: {name} was accepted ({status} {out})"
        )
    _empty(test_database_url, user_id)


def test_demo_funds_without_a_key_credits_each_time(api, test_database_url, fresh_user):
    user_id = fresh_user()
    _empty(test_database_url, user_id)

    first = _demo(api, user_id, {"amount": 1000})
    second = _demo(api, user_id, {"amount": 1000})

    assert (first.status_code, second.status_code) == (200, 200), (first.text, second.text)
    assert _seed_transfers(test_database_url, user_id) == 2
    assert balance_of(test_database_url, user_id) == 2000
