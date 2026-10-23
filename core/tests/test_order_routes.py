"""The order routes over HTTP: list, detail, and the ship and deliver simulators (contracts
§4, §5, §6, D33, D37, D38, Q4).

Every test builds its own users, catalog rows and orders (paid by checkout.checkout) and
first asserts its starting state. A rule's failing assert carries the rule's name.
"""

import time
from datetime import UTC, timedelta

import httpx
from checkout_helpers import (
    add_seller,
    add_variant,
    approval_body,
    as_user,
    connect,
    enrolled_actor,
    fund,
    insert_mandate,
    record,
    slot,
    status_of,
)
from conftest import T0
from order_helpers import (
    Call,
    answer,
    balance_of,
    escrow_of,
    failing_trigger,
    held_lock,
    log_of,
    paid,
    refused,
    shipped_at_of,
)
from psycopg.rows import dict_row

from core import carts, check, payment


def _ship(api, user_id: str, order_id: str):
    return api.post(f"/orders/{order_id}/ship", headers=as_user(user_id))


def _deliver(api, user_id: str, order_id: str, body: object):
    return api.post(f"/orders/{order_id}/deliver", headers=as_user(user_id), json=body)


def _detail(api, user_id: str, order_id: str) -> tuple:
    return answer(api.get(f"/orders/{order_id}", headers=as_user(user_id)))


def _list(api, user_id: str) -> tuple:
    return answer(api.get("/orders", headers=as_user(user_id)))


def _revoke(api, user_id: str, intent_id: str):
    return api.post(f"/intents/{intent_id}/revoke", headers=as_user(user_id))


def _transfers(url: str, order_id: str, kind: str) -> int:
    with connect(url) as conn:
        return conn.execute(
            "SELECT count(*) FROM ledger_transfers WHERE order_id = %s AND kind = %s",
            [order_id, kind],
        ).fetchone()[0]


def _delivered_at(url: str, order_id: str):
    with connect(url) as conn:
        query = "SELECT delivered_at FROM orders WHERE order_id = %s"
        return conn.execute(query, [order_id]).fetchone()[0]


def _status(url: str, intent_id: str) -> str:
    with connect(url) as conn:
        return status_of(conn, intent_id)


def _fulfilling(url: str, p) -> None:
    """The starting state of a fresh paid order: HELD, unshipped, mandate FULFILLING."""
    assert escrow_of(url, p.order_id) == "HELD"
    assert shipped_at_of(url, p.order_id) is None
    assert _status(url, p.s.intent_id) == "FULFILLING"


def _shipped(api, url: str, fresh_user):
    p = paid(url, fresh_user)
    _fulfilling(url, p)
    r = _ship(api, p.s.user_id, p.order_id)
    assert r.status_code == 200, r.text
    return p


def test_orders_lists_only_the_callers_orders_newest_first(api, test_database_url, fresh_user):
    a, b = fresh_user(), fresh_user()
    assert _list(api, a) == (200, {"orders": []})
    hours = (1, 3, 2)
    made = {
        h: paid(test_database_url, fresh_user, user_id=a, now=T0 + timedelta(hours=h)).order_id
        for h in hours
    }
    paid(test_database_url, fresh_user, user_id=b)

    status, body = _list(api, a)

    assert status == 200, body
    ids = [order["order_id"] for order in body["orders"]]
    assert len(ids) == 3 and set(ids) == set(made.values()), (
        f"orders_own_only: the list is not exactly the caller's three orders (got {ids})"
    )
    assert ids == [made[3], made[2], made[1]], (
        f"orders_newest_first: the orders are not newest first (got {ids})"
    )


def test_order_detail_of_another_users_order_is_not_found(api, test_database_url, fresh_user):
    p = paid(test_database_url, fresh_user)
    stranger = fresh_user()
    status, body = _detail(api, p.s.user_id, p.order_id)
    assert status == 200 and body["order_id"] == p.order_id, body

    foreign = _detail(api, stranger, p.order_id)
    missing = _detail(api, stranger, "ord_missing")

    assert foreign == refused(404, "not_found"), (
        f"order_owner_only: another user's order was shown ({foreign})"
    )
    assert missing == foreign


def test_order_view_is_as_at_checkout(api, test_database_url, fresh_user):
    p = paid(test_database_url, fresh_user)
    _fulfilling(test_database_url, p)
    variant = p.s.variants[0]
    expected = {
        "order_id": p.order_id,
        "intent_id": p.s.intent_id,
        "cart_hash": p.s.cart_hash,
        "amount": 5000,
        "escrow": "HELD",
        "shipped_at": None,
        "delivered_at": None,
        "created_at": "2030-01-01T00:00:00Z",
        "status": "FULFILLING",
        "mode": "autonomous",
        "seller_id": p.s.seller_id,
        "seller_name": "Test Shop",
        "items": [
            {
                "slot": "slot1",
                "product_id": variant["product_id"],
                "variant_id": variant["variant_id"],
                "prod_name": "Test Joggers",
                "category": "Trousers",
                "color": "Black",
                "size": "M",
                "qty": 1,
                "unit_price": 5000,
                "image_url": None,
            }
        ],
    }
    rise = api.post(
        f"/demo/variants/{variant['variant_id']}/price",
        headers=as_user(p.s.user_id),
        json={"price": 7000},
    )
    assert rise.status_code == 200 and rise.json()["runs_started"] == [], rise.text
    with connect(test_database_url) as conn:
        conn.execute(
            "UPDATE products SET prod_name = 'Renamed' WHERE product_id = %s",
            [variant["product_id"]],
        )
        conn.execute(
            "UPDATE variants SET color = 'White' WHERE variant_id = %s", [variant["variant_id"]]
        )

    status, detail = _detail(api, p.s.user_id, p.order_id)
    listed = _list(api, p.s.user_id)

    assert status == 200, detail
    assert {k: v for k, v in detail.items() if k not in ("verdict", "log")} == expected
    assert listed == (200, {"orders": [expected]})


def test_order_detail_has_the_paid_carts_verdict_and_the_log(api, test_database_url, fresh_user):
    p = paid(test_database_url, fresh_user)
    with connect(test_database_url) as conn:
        newer = add_variant(conn, seller_id=p.s.seller_id, price=4000)
        items = [{"slot": "slot1", "variant_id": newer["variant_id"], "qty": 1}]
        record(conn, p.s.intent_id, items, "fail")
        latest = carts.latest_cart(conn, p.s.intent_id)
        log = conn.cursor(row_factory=dict_row).execute(
            "SELECT intent_id, from_status, to_status, actor, reason, at FROM mandate_log"
            " WHERE intent_id = %s ORDER BY log_id",
            [p.s.intent_id],
        )
        expected_log = [
            {
                "intent_id": e["intent_id"],
                "from": e["from_status"],
                "to": e["to_status"],
                "actor": e["actor"],
                "reason": e["reason"],
                "at": e["at"].astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            for e in log.fetchall()
        ]
    assert latest["verdict"]["overall"] == "fail", "the newer failing cart must be the latest"

    status, detail = _detail(api, p.s.user_id, p.order_id)

    assert status == 200, detail
    assert detail["verdict"] == p.s.verdict, (
        f"paid_cart_by_hash: the verdict is not the paid cart's (got {detail['verdict']})"
    )
    assert detail["log"] == expected_log
    last = detail["log"][-1]
    assert (last["from"], last["to"], last["actor"]) == ("APPROVED", "FULFILLING", "platform_ops")


def test_ship_sets_shipped_at_once_for_any_user(api, clock, test_database_url, fresh_user):
    p = paid(test_database_url, fresh_user)
    _fulfilling(test_database_url, p)
    other = fresh_user()
    clock.now = T0 + timedelta(hours=1)

    first = _ship(api, other, p.order_id)

    status, body = answer(first)
    assert status == 200, body
    assert body["order_id"] == p.order_id and body["shipped_at"] == "2030-01-01T01:00:00Z"
    clock.now = T0 + timedelta(hours=2)

    second = _ship(api, other, p.order_id)

    assert answer(second) == refused(409, "already_shipped"), (
        f"ship_once: a shipped order was shipped again ({second.status_code} {second.text})"
    )
    assert shipped_at_of(test_database_url, p.order_id) == T0 + timedelta(hours=1)


def test_ship_refuses_a_settled_order(api, test_database_url, fresh_user):
    refunded = paid(test_database_url, fresh_user)
    _fulfilling(test_database_url, refunded)
    with connect(test_database_url) as conn, conn.transaction():
        payment.refund(conn, refunded.order_id)
    assert escrow_of(test_database_url, refunded.order_id) == "REFUNDED"

    r = _ship(api, refunded.s.user_id, refunded.order_id)

    assert answer(r) == refused(409, "not_held"), (
        f"ship_needs_held: a refunded order was shipped ({r.status_code} {r.text})"
    )
    assert shipped_at_of(test_database_url, refunded.order_id) is None

    done = _shipped(api, test_database_url, fresh_user)
    delivered = _deliver(api, done.s.user_id, done.order_id, {"matches": True})
    assert delivered.status_code == 200, delivered.text

    r = _ship(api, done.s.user_id, done.order_id)

    assert answer(r) == refused(409, "not_held"), r.text


def test_deliver_match_releases_escrow_and_completes(api, test_database_url, fresh_user):
    p = _shipped(api, test_database_url, fresh_user)
    seller = payment.seller_account(p.s.seller_id)
    with connect(test_database_url) as conn:
        seller_before = payment.balance(conn, seller)
    buyer_before = balance_of(test_database_url, p.s.user_id)

    r = _deliver(api, p.s.user_id, p.order_id, {"matches": True})

    status, body = answer(r)
    assert status == 200, body
    outcome = (body["escrow"], body["status"], body["delivered_at"] is not None)
    assert outcome == ("RELEASED", "COMPLETED", True), (
        f"deliver_match_releases: a match did not release and complete (got {outcome})"
    )
    with connect(test_database_url) as conn:
        assert payment.balance(conn, seller) == seller_before + 5000
    assert balance_of(test_database_url, p.s.user_id) == buyer_before
    assert log_of(test_database_url, p.s.intent_id)[-1][:3] == (
        "FULFILLING",
        "COMPLETED",
        "platform_ops",
    )


def _unreachable_llm(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("the LLM service is down", request=request)


def test_deliver_with_a_real_exception_row_completes_with_exceptions(
    api, test_database_url, fresh_user
):
    actor = enrolled_actor(api, fresh_user)
    soft_slot = {**slot("slot1"), "soft": [{"id": "soft1", "text": "soft brushed cotton"}]}
    with connect(test_database_url) as conn:
        variant = add_variant(conn, seller_id=add_seller(conn))
        intent_id = insert_mandate(conn, actor.user_id, mode="confirm", slots=[soft_slot])
        fund(conn, actor.user_id, 20000)
        items = [{"slot": "slot1", "variant_id": variant["variant_id"], "qty": 1}]
        cart = carts.price_cart(conn, intent_id, items)
        mandate = (
            conn.cursor(row_factory=dict_row)
            .execute("SELECT * FROM mandates WHERE intent_id = %s", [intent_id])
            .fetchone()
        )
        transport = httpx.MockTransport(_unreachable_llm)
        with httpx.Client(base_url="http://llm.test", transport=transport) as llm:
            verdict = check.check_cart(conn, mandate, cart, llm=llm, now=T0)
        cart_hash = carts.record_check(conn, intent_id, cart, verdict, now=T0)
        stored = carts.latest_cart(conn, intent_id)["verdict"]
    assert any(row["result"] == "exception" for row in stored["constraints"]), (
        "the judge did not fail closed into an exception row"
    )
    headers = as_user(actor.user_id)
    approved = api.post(
        f"/intents/{intent_id}/approve-cart",
        headers=headers,
        json=approval_body(actor, cart_hash),
    )
    assert approved.status_code == 200, approved.text
    order_id = approved.json()["order_id"]
    assert _ship(api, actor.user_id, order_id).status_code == 200

    r = _deliver(api, actor.user_id, order_id, {"matches": True})

    status, body = answer(r)
    assert status == 200, body
    assert body["status"] == "COMPLETED_WITH_EXCEPTIONS", (
        f"deliver_exceptions: a cart with an exception row ended {body['status']}"
    )
    assert body["escrow"] == "RELEASED"
    assert log_of(test_database_url, intent_id)[-1][:3] == (
        "FULFILLING",
        "COMPLETED_WITH_EXCEPTIONS",
        "platform_ops",
    )


def test_deliver_mismatch_refunds_and_fails(api, test_database_url, fresh_user):
    p = _shipped(api, test_database_url, fresh_user)
    assert balance_of(test_database_url, p.s.user_id) == 50000 - 5000

    r = _deliver(api, p.s.user_id, p.order_id, {"matches": False})

    status, body = answer(r)
    assert status == 200, body
    assert (body["escrow"], body["status"]) == ("REFUNDED", "FAILED")
    assert body["delivered_at"] is not None, "a mismatch must set delivered_at (Q4 b)"
    assert balance_of(test_database_url, p.s.user_id) == 50000
    assert log_of(test_database_url, p.s.intent_id)[-1][:3] == (
        "FULFILLING",
        "FAILED",
        "platform_ops",
    )


def test_deliver_refuses_before_shipping_and_after_settling(api, test_database_url, fresh_user):
    p = paid(test_database_url, fresh_user)
    _fulfilling(test_database_url, p)

    early = _deliver(api, p.s.user_id, p.order_id, {"matches": True})

    assert answer(early) == refused(409, "not_shipped"), (
        f"deliver_needs_shipped: an unshipped order was delivered ({early.text})"
    )
    _fulfilling(test_database_url, p)
    assert _ship(api, p.s.user_id, p.order_id).status_code == 200
    first = _deliver(api, p.s.user_id, p.order_id, {"matches": True})
    assert first.status_code == 200, first.text

    again = _deliver(api, p.s.user_id, p.order_id, {"matches": True})

    assert answer(again) == refused(409, "not_held"), (
        f"deliver_needs_held: a settled order was delivered again ({again.status_code}"
        f" {again.text})"
    )

    revoked = paid(test_database_url, fresh_user)
    r = _revoke(api, revoked.s.user_id, revoked.s.intent_id)
    assert r.status_code == 200, r.text
    assert escrow_of(test_database_url, revoked.order_id) == "REFUNDED"

    late = _deliver(api, revoked.s.user_id, revoked.order_id, {"matches": True})

    assert answer(late) == refused(409, "not_held"), late.text


def test_deliver_moves_escrow_and_mandate_together(api, test_database_url, fresh_user):
    p = _shipped(api, test_database_url, fresh_user)
    points = [
        ("mandate_log", "intent_id", p.s.intent_id),
        ("ledger_transfers", "order_id", p.order_id),
    ]

    for table, column, value in points:
        with failing_trigger(test_database_url, table, column, value):
            r = _deliver(api, p.s.user_id, p.order_id, {"matches": True})

        assert r.status_code == 500, f"a failing {table} insert did not fail deliver ({r.text})"
        assert escrow_of(test_database_url, p.order_id) == "HELD"
        assert _transfers(test_database_url, p.order_id, "release") == 0
        assert _status(test_database_url, p.s.intent_id) == "FULFILLING"
        assert _delivered_at(test_database_url, p.order_id) is None

    r = _deliver(api, p.s.user_id, p.order_id, {"matches": True})

    assert r.status_code == 200, r.text


def test_deliver_and_revoke_on_one_mandate_do_not_deadlock(api, test_database_url, fresh_user):
    p = _shipped(api, test_database_url, fresh_user)
    lock = "SELECT order_id FROM orders WHERE order_id = %s FOR UPDATE"

    with held_lock(test_database_url, lock, [p.order_id]):
        deliver = Call(lambda: _deliver(api, p.s.user_id, p.order_id, {"matches": True}))
        time.sleep(0.5)
        revoke = Call(lambda: _revoke(api, p.s.user_id, p.s.intent_id))
        time.sleep(0.5)
        assert deliver.waiting() and revoke.waiting(), "deliver and revoke must both wait"

    delivered, revoked = answer(deliver.join()), answer(revoke.join())
    assert delivered[0] == 200 and delivered[1]["status"] == "COMPLETED", (
        f"deliver_locks_mandate: deliver did not complete ({delivered})"
    )
    assert revoked == refused(409, "terminal_state"), (
        f"deliver_locks_mandate: revoke did not queue behind deliver ({revoked})"
    )


def test_deliver_body_must_be_a_strict_boolean(api, test_database_url, fresh_user):
    p = _shipped(api, test_database_url, fresh_user)
    bodies = [{"matches": "true"}, {"matches": 1}, {"matches": True, "x": 1}, {}]

    for body in bodies:
        r = _deliver(api, p.s.user_id, p.order_id, body)

        status, out = answer(r)
        detail = out.get("detail") if isinstance(out, dict) else None
        assert status == 422 and isinstance(detail, list), (
            f"deliver_body_strict: {body} was not a validation 422 ({status} {out})"
        )
    assert escrow_of(test_database_url, p.order_id) == "HELD"


def test_unknown_order_is_not_found(api, fresh_user):
    user_id = fresh_user()
    not_found = refused(404, "not_found")

    assert _detail(api, user_id, "ord_missing") == not_found
    assert answer(_ship(api, user_id, "ord_missing")) == not_found
    assert answer(_deliver(api, user_id, "ord_missing", {"matches": True})) == not_found


def test_payment_routes_refuse_an_unknown_user(api, test_database_url, fresh_user):
    p = paid(test_database_url, fresh_user)
    _fulfilling(test_database_url, p)
    balance = balance_of(test_database_url, p.s.user_id)
    calls = [
        ("GET", "/wallet", None),
        ("POST", "/wallet/demo-funds", {"amount": 1000}),
        ("GET", "/orders", None),
        ("GET", f"/orders/{p.order_id}", None),
        ("POST", f"/orders/{p.order_id}/ship", None),
        ("POST", f"/orders/{p.order_id}/deliver", {"matches": True}),
        ("POST", f"/intents/{p.s.intent_id}/revoke", None),
    ]
    unknown = "usr_nobody_" + p.order_id
    for headers in ({}, {"X-Demo-User": unknown}):
        for method, path, body in calls:
            r = api.request(method, path, headers=headers, json=body)

            assert answer(r) == refused(401, "unknown_user"), (method, path, headers, r.text)
    _fulfilling(test_database_url, p)
    assert balance_of(test_database_url, p.s.user_id) == balance
    assert balance_of(test_database_url, unknown) == 0


def test_order_of_a_removed_seller_shows_the_seller_id(api, test_database_url, fresh_user):
    p = paid(test_database_url, fresh_user)
    status, before = _detail(api, p.s.user_id, p.order_id)
    assert status == 200 and before["seller_name"] == "Test Shop", before
    with connect(test_database_url) as conn, conn.transaction():
        variant_ids = [v["variant_id"] for v in p.s.variants]
        product_ids = [v["product_id"] for v in p.s.variants]
        conn.execute("DELETE FROM variants WHERE variant_id = ANY(%s)", [variant_ids])
        conn.execute("DELETE FROM products WHERE product_id = ANY(%s)", [product_ids])
        conn.execute("DELETE FROM sellers WHERE seller_id = %s", [p.s.seller_id])
    with connect(test_database_url) as conn:
        gone = conn.execute("SELECT 1 FROM sellers WHERE seller_id = %s", [p.s.seller_id])
        assert gone.fetchone() is None, "the seller row must be gone"

    listed = _list(api, p.s.user_id)
    status, after = _detail(api, p.s.user_id, p.order_id)

    names = [o["seller_name"] for o in listed[1]["orders"]] if listed[0] == 200 else None
    assert names == [p.s.seller_id], (
        f"seller_name_fallback: a removed seller did not show its id in the list ({listed})"
    )
    assert status == 200 and after == {**before, "seller_name": p.s.seller_id}, after
