"""price_cart and record_check (contracts §2, §4, D14), against the test database."""

from checkout_helpers import (
    add_seller,
    add_variant,
    connect,
    count,
    insert_mandate,
    make_verdict,
    raised,
    slot,
)
from conftest import T0

from core.canonical import canonical_hash
from core.carts import UnknownVariant, price_cart, record_check

ITEM_KEYS = {"slot", "variant_id", "product_id", "qty", "unit_price"}
CART_KEYS = {"intent_id", "seller_id", "items", "total", "currency"}


def test_price_cart_takes_prices_and_seller_from_the_database(test_database_url, fresh_user):
    with connect(test_database_url) as conn:
        seller_id = add_seller(conn)
        variant = add_variant(conn, seller_id=seller_id, price=4999)
        intent_id = insert_mandate(conn, fresh_user())
        pick = [
            {
                "slot": "slot1",
                "variant_id": variant["variant_id"],
                "qty": 2,
                "unit_price": 1,
                "seller_id": "sel_wrong",
                "total": 2,
            }
        ]
        assert pick[0]["unit_price"] != variant["price"], "the pick must differ from the catalog"

        cart = price_cart(conn, intent_id, pick)

        assert set(cart) == CART_KEYS
        assert cart["intent_id"] == intent_id
        assert cart["seller_id"] == seller_id
        assert cart["currency"] == "SGD"
        assert cart["total"] == 4999 * 2
        assert len(cart["items"]) == 1
        assert set(cart["items"][0]) == ITEM_KEYS
        assert cart["items"][0] == {
            "slot": "slot1",
            "variant_id": variant["variant_id"],
            "product_id": variant["product_id"],
            "qty": 2,
            "unit_price": 4999,
        }


def test_price_cart_orders_items_by_slot_position(test_database_url, fresh_user):
    with connect(test_database_url) as conn:
        seller_id = add_seller(conn)
        first = add_variant(conn, seller_id=seller_id, price=1000)
        second = add_variant(conn, seller_id=seller_id, price=2000)
        intent_id = insert_mandate(conn, fresh_user(), slots=[slot("slot1"), slot("slot2")])
        pick = [
            {"slot": "slot2", "variant_id": second["variant_id"], "qty": 1},
            {"slot": "slot1", "variant_id": first["variant_id"], "qty": 1},
        ]
        assert [item["slot"] for item in pick] == ["slot2", "slot1"], "pick must be reversed"

        cart = price_cart(conn, intent_id, pick)

        got = [item["slot"] for item in cart["items"]]
        assert got == ["slot1", "slot2"], "items_in_slot_order: items are not in slot order"


def test_price_cart_unknown_variant_raises(test_database_url, fresh_user):
    with connect(test_database_url) as conn:
        intent_id = insert_mandate(conn, fresh_user())
        pick = [{"slot": "slot1", "variant_id": "var_does_not_exist", "qty": 1}]

        error = raised(lambda: price_cart(conn, intent_id, pick), UnknownVariant)

        assert error is not None, "an unknown variant did not raise UnknownVariant"


def test_record_check_stores_the_cart_and_its_verdict(test_database_url, fresh_user):
    with connect(test_database_url) as conn:
        seller_id = add_seller(conn)
        variant = add_variant(conn, seller_id=seller_id)
        intent_id = insert_mandate(conn, fresh_user())
        assert count(conn, "carts", "intent_id", intent_id) == 0
        pick = [{"slot": "slot1", "variant_id": variant["variant_id"], "qty": 1}]
        cart = price_cart(conn, intent_id, pick)
        verdict = make_verdict(intent_id, canonical_hash(cart), "pass")

        cart_hash = record_check(conn, intent_id, cart, verdict, now=T0)

        assert cart_hash == canonical_hash(cart)
        rows = conn.execute(
            "SELECT cart, cart_hash, verdict, cart_seq FROM carts WHERE intent_id = %s", [intent_id]
        ).fetchall()
        assert len(rows) == 1
        assert rows[0][:3] == (cart, cart_hash, verdict)

        second_verdict = make_verdict(intent_id, cart_hash, "exception")
        record_check(conn, intent_id, cart, second_verdict, now=T0)

        seqs = conn.execute(
            "SELECT cart_seq, verdict FROM carts WHERE intent_id = %s ORDER BY cart_seq",
            [intent_id],
        ).fetchall()
        assert len(seqs) == 2
        assert seqs[1][0] > seqs[0][0], "the second call must make a newer row"
        assert seqs[1][1] == second_verdict


def test_record_check_writes_checkout_hash_only_for_an_autonomous_pass(
    test_database_url, fresh_user
):
    with connect(test_database_url) as conn:
        seller_id = add_seller(conn)
        variant = add_variant(conn, seller_id=seller_id)
        pick = [{"slot": "slot1", "variant_id": variant["variant_id"], "qty": 1}]
        cases = [
            ("autonomous", "fail"),
            ("autonomous", "exception"),
            ("confirm", "pass"),
            ("autonomous", "pass"),
        ]
        for mode, overall in cases:
            intent_id = insert_mandate(conn, fresh_user(), mode=mode)
            start = conn.execute(
                "SELECT checkout_hash FROM mandates WHERE intent_id = %s", [intent_id]
            ).fetchone()[0]
            assert start is None, f"{mode} {overall}: mandate started with a hash"
            cart = price_cart(conn, intent_id, pick)
            verdict = make_verdict(intent_id, canonical_hash(cart), overall)

            cart_hash = record_check(conn, intent_id, cart, verdict, now=T0)

            stored = conn.execute(
                "SELECT checkout_hash FROM mandates WHERE intent_id = %s", [intent_id]
            ).fetchone()[0]
            if (mode, overall) == ("autonomous", "pass"):
                assert stored == cart_hash, "an autonomous pass did not write checkout_hash"
            else:
                assert stored is None, (
                    "hash_on_autonomous_pass: checkout_hash written for a cart that is not an "
                    f"autonomous pass ({mode}, {overall})"
                )
