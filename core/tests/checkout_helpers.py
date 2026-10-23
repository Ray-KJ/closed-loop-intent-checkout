"""Shared setup for the checkout tests: catalog rows, a mandate in either mode, a funded user
with a passkey, and a recorded cart.

Everything uses fresh random ids, so a test never depends on what an earlier one left. Setup
is plain SQL and `core.payment.seed_wallet`; the code under test is called only where a test
names it. `Scenario` is one mandate with its catalog, its funds and (unless asked not to) its
recorded cart.
"""

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime

import psycopg
from conftest import T0
from psycopg.types.json import Jsonb
from softauthn import SoftAuthenticator, b64url

from core import carts, payment
from core.canonical import canonical_hash
from core.db import CONNECT_KWARGS

EXPIRES_AT = "2030-06-01T00:00:00Z"
AFTER_EXPIRY = datetime(2030, 7, 1, tzinfo=UTC)
GARBAGE = {
    "credential_id": "AAAA",
    "authenticator_data": "AAAA",
    "client_data_json": "AAAA",
    "signature": "AAAA",
}


def rid(prefix: str) -> str:
    return prefix + secrets.token_hex(8)


def connect(url: str) -> psycopg.Connection:
    return psycopg.connect(url, **CONNECT_KWARGS)


def raised(fn, *types):
    """Run `fn`; return the exception of one of `types` it raised, or None. A test asserts on
    the result, so a rule that stops raising fails on the rule's own message."""
    try:
        fn()
    except types as e:
        return e
    return None


def as_user(user_id: str) -> dict:
    return {"X-Demo-User": user_id}


def count(conn: psycopg.Connection, table: str, column: str, value: str) -> int:
    query = f"SELECT count(*) FROM {table} WHERE {column} = %s"  # noqa: S608
    return conn.execute(query, [value]).fetchone()[0]


def status_of(conn: psycopg.Connection, intent_id: str) -> str:
    return conn.execute("SELECT status FROM mandates WHERE intent_id = %s", [intent_id]).fetchone()[
        0
    ]


def slot(slot_id: str, qty: int = 1) -> dict:
    return {
        "id": slot_id,
        "hard": {"category": None, "color": None, "size": None, "max_price": 20000, "qty": qty},
        "soft": [],
    }


def add_seller(conn: psycopg.Connection) -> str:
    seller_id = rid("sel_t")
    conn.execute("INSERT INTO sellers (seller_id, name) VALUES (%s, %s)", [seller_id, "Test Shop"])
    return seller_id


def add_variant(
    conn: psycopg.Connection, *, seller_id: str, price: int = 5000, stock: int = 5
) -> dict:
    product_id, variant_id = rid("prd_t"), rid("var_t")
    view = {"prod_name": "Test Joggers", "category": "Trousers", "color": "Black", "size": "M"}
    conn.execute(
        "INSERT INTO products (product_id, prod_name, category, index_group, detail_desc,"
        " seller_id) VALUES (%s, %s, %s, 'Ladieswear', 'plain joggers', %s)",
        [product_id, view["prod_name"], view["category"], seller_id],
    )
    conn.execute(
        "INSERT INTO variants (variant_id, product_id, color, size, price, stock)"
        " VALUES (%s, %s, %s, %s, %s, %s)",
        [variant_id, product_id, view["color"], view["size"], price, stock],
    )
    return {"variant_id": variant_id, "product_id": product_id, "price": price, **view}


def insert_mandate(
    conn: psycopg.Connection,
    user_id: str,
    *,
    mode: str = "autonomous",
    status: str = "APPROVED",
    slots: list[dict] | None = None,
    expires_at: str = EXPIRES_AT,
) -> str:
    intent_id = rid("int_t")
    conn.execute(
        "INSERT INTO mandates (intent_id, user_id, raw_request, mode, slots, max_total,"
        " seller_allowlist, expires_at, status, created_at)"
        " VALUES (%s, %s, 'joggers', %s, %s, NULL, NULL, %s, %s, %s)",
        [intent_id, user_id, mode, Jsonb(slots or [slot("slot1")]), expires_at, status, T0],
    )
    return intent_id


def fund(conn: psycopg.Connection, user_id: str, cents: int) -> None:
    with conn.transaction():
        payment.seed_wallet(conn, user_id, cents, idempotency_key=rid("seed_t"))


def fund_user(url: str, user_id: str, cents: int) -> None:
    with connect(url) as conn:
        fund(conn, user_id, cents)


class Actor:
    """A user with one passkey. `sign` returns an assertion with a rising sign count."""

    def __init__(self, user_id: str) -> None:
        self.user_id = user_id
        self.auth = SoftAuthenticator()
        self.count = 0

    @property
    def credential_id(self) -> str:
        return self.auth.credential_id

    def sign(self, challenge: bytes) -> dict:
        self.count += 1
        return self.auth.sign(challenge, sign_count=self.count)


def enrolled_actor(api, fresh_user) -> Actor:
    """A fresh user whose passkey is enrolled through the real routes."""
    actor = Actor(fresh_user())
    begin = api.post("/passkeys/register/begin", headers=as_user(actor.user_id))
    assert begin.status_code == 200, begin.text
    finish = api.post(
        "/passkeys/register/finish",
        headers=as_user(actor.user_id),
        json=actor.auth.attest(begin.json()["challenge"]),
    )
    assert finish.status_code == 201, finish.text
    return actor


def challenge_of(cart_hash: str) -> bytes:
    """The cart hash as 32 raw bytes, the value `/approve-cart` verifies."""
    return bytes.fromhex(cart_hash.removeprefix("sha256:"))


@dataclass
class Scenario:
    user_id: str
    intent_id: str
    seller_id: str
    variants: list[dict]
    cart: dict | None
    cart_hash: str | None
    verdict: dict | None
    items: list[dict]


def make_verdict(intent_id: str, cart_hash: str, overall: str) -> dict:
    return {
        "intent_id": intent_id,
        "cart_hash": cart_hash,
        "overall": overall,
        "constraints": [],
        "checked_at": "2030-01-01T00:00:00Z",
    }


def record(conn: psycopg.Connection, intent_id: str, items: list[dict], overall: str = "pass"):
    """Price the pick, store it with a verdict for that cart; return (cart, hash, verdict)."""
    cart = carts.price_cart(conn, intent_id, items)
    verdict = make_verdict(intent_id, canonical_hash(cart), overall)
    cart_hash = carts.record_check(conn, intent_id, cart, verdict, now=T0)
    assert cart_hash == verdict["cart_hash"]
    return cart, cart_hash, verdict


def scenario(
    url: str,
    fresh_user,
    *,
    user_id: str | None = None,
    mode: str = "autonomous",
    status: str = "APPROVED",
    prices: tuple[int, ...] = (5000,),
    qtys: tuple[int, ...] | None = None,
    stock: int = 5,
    funds: int = 50000,
    overall: str = "pass",
    recorded: bool = True,
    expires_at: str = EXPIRES_AT,
) -> Scenario:
    """A mandate with one slot per price, one seller, funds, and a recorded cart."""
    user_id = user_id or fresh_user()
    qtys = qtys or tuple(1 for _ in prices)
    with connect(url) as conn:
        seller_id = add_seller(conn)
        variants = [add_variant(conn, seller_id=seller_id, price=p, stock=stock) for p in prices]
        slots = [slot(f"slot{i + 1}", qtys[i]) for i in range(len(prices))]
        intent_id = insert_mandate(
            conn, user_id, mode=mode, status=status, slots=slots, expires_at=expires_at
        )
        if funds:
            fund(conn, user_id, funds)
        items = [
            {"slot": f"slot{i + 1}", "variant_id": v["variant_id"], "qty": qtys[i]}
            for i, v in enumerate(variants)
        ]
        cart = cart_hash = verdict = None
        if recorded:
            cart, cart_hash, verdict = record(conn, intent_id, items, overall)
    return Scenario(user_id, intent_id, seller_id, variants, cart, cart_hash, verdict, items)


def insert_unchecked_cart(conn: psycopg.Connection, s: Scenario) -> None:
    """A newest cart with no verdict, as the orchestrator leaves it before the check."""
    cart = carts.price_cart(conn, s.intent_id, s.items)
    conn.execute(
        "INSERT INTO carts (intent_id, cart, cart_hash, verdict, created_at)"
        " VALUES (%s, %s, %s, NULL, %s)",
        [s.intent_id, Jsonb(cart), canonical_hash(cart), T0],
    )


def approval_body(actor: Actor, cart_hash: str) -> dict:
    """An assertion over the cart hash's 32 raw bytes."""
    return actor.sign(challenge_of(cart_hash))


def b64(data: bytes) -> str:
    return b64url(data)
