"""Product photos: `image_url` on catalog variants and order items, and the open image route
(C40).

Every test that needs a photo points CATALOG_IMAGES_DIR at its own `tmp_path` and writes a
small fake JPEG there. Catalog rows are invented (no H&M text, D18), with random 10-digit
articles starting with 9, so they match no real photo and no other test's rows. The trap
test alone uses the trap's fixed ids and truncates the catalog first, as test_demo_trap.py
does. Assert messages are fixed strings: the deletion rows grep for them.
"""

import copy
import secrets

from checkout_helpers import add_seller, as_user, connect, fund, insert_mandate, record, slot
from conftest import T0
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from core import checkout, images
from core.agent import ScriptedAgent
from core.app import create_app
from core.demo_trap import plant_demo_trap

VARIANT_KEYS = ["variant_id", "color", "size", "price", "image_url"]
AGENT_VARIANT_KEYS = {"variant_id", "color", "size", "price"}
# "cotton" at [31, 37), where the trap swaps its word.
TRAP_SOURCE_TEXT = "Invented joggers, a test-only, cotton blend; spare cotton cord in the pocket."

INSERT_PRODUCT = (
    "INSERT INTO products (product_id, prod_name, category, index_group, detail_desc, seller_id)"
    " VALUES (%s, %s, %s, 'Ladieswear', %s, %s)"
)
INSERT_VARIANT = (
    "INSERT INTO variants (variant_id, product_id, color, size, price, stock)"
    " VALUES (%s, %s, %s, 'M', %s, 5)"
)


class RecordingAgent:
    """ScriptedAgent, keeping a copy of every request."""

    def __init__(self) -> None:
        self.requests: list[dict] = []

    def step(self, request: dict) -> dict:
        self.requests.append(copy.deepcopy(request))
        return ScriptedAgent().step(request)


def _article() -> str:
    return "9" + f"{secrets.randbelow(10**9):09d}"


def _token() -> str:
    """A word no other row holds, for `?q=`."""
    return "zq" + secrets.token_hex(6)


def _jpeg(article: str) -> bytes:
    return b"\xff\xd8test-" + article.encode()


def _write_photo(images_dir, article: str):
    path = images_dir / article[:3] / f"{article}.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_jpeg(article))
    return path


def _add_product(
    conn,
    seller_id: str,
    article: str,
    *,
    word: str,
    category: str = "Trousers",
    color: str = "Black",
    price: int = 5000,
) -> tuple[str, str]:
    """An invented product with one in-stock size-M variant `var_<article>_M`."""
    product_id, variant_id = "prd_t" + secrets.token_hex(8), f"var_{article}_M"
    conn.execute(
        INSERT_PRODUCT, [product_id, f"Test {word}", category, f"Plain {word} item.", seller_id]
    )
    conn.execute(INSERT_VARIANT, [variant_id, product_id, color, price])
    return product_id, variant_id


def _variant(products: list[dict], variant_id: str) -> dict | None:
    for product in products:
        for variant in product["variants"]:
            if variant["variant_id"] == variant_id:
                return variant
    return None


def _search(client, user_id: str, word: str) -> list[dict]:
    r = client.get(f"/catalog/search?q={word}", headers=as_user(user_id))
    assert r.status_code == 200, r.text
    return r.json()["products"]


def _product(client, user_id: str, product_id: str) -> dict:
    r = client.get(f"/catalog/products/{product_id}", headers=as_user(user_id))
    assert r.status_code == 200, r.text
    return r.json()


def _paid_order(conn, user_id: str, variant_id: str) -> str:
    """An autonomous APPROVED mandate, funded, its pass cart on the variant, checked out."""
    intent_id = insert_mandate(conn, user_id)
    fund(conn, user_id, 50000)
    record(conn, intent_id, [{"slot": "slot1", "variant_id": variant_id, "qty": 1}])
    return checkout.checkout(conn, intent_id, now=T0)


def _order_items(client, user_id: str, order_id: str) -> list[dict]:
    r = client.get(f"/orders/{order_id}", headers=as_user(user_id))
    assert r.status_code == 200, r.text
    return r.json()["items"]


def _reasons(r) -> list:
    return r.json()["detail"]["reasons"]


def test_search_variant_carries_image_url(
    test_database_url, client, fresh_user, monkeypatch, tmp_path
):
    monkeypatch.setenv("CATALOG_IMAGES_DIR", str(tmp_path))
    article, word = _article(), _token()
    photo = _write_photo(tmp_path, article)
    with connect(test_database_url) as conn:
        _, variant_id = _add_product(conn, add_seller(conn), article, word=word)
    assert photo.is_file()

    variant = _variant(_search(client, fresh_user(), word), variant_id)

    assert variant is not None, "search did not list the variant"
    got = variant.get("image_url")
    assert got == f"/api/catalog/images/{article}.jpg", f"search image_url: {got!r}"
    assert list(variant) == VARIANT_KEYS


def test_product_variant_carries_image_url(
    test_database_url, client, fresh_user, monkeypatch, tmp_path
):
    monkeypatch.setenv("CATALOG_IMAGES_DIR", str(tmp_path))
    article = _article()
    url = f"/api/catalog/images/{article}.jpg"
    _write_photo(tmp_path, article)
    with connect(test_database_url) as conn:
        product_id, variant_id = _add_product(conn, add_seller(conn), article, word=_token())

    variant = _variant([_product(client, fresh_user(), product_id)], variant_id)

    assert variant is not None, "product route did not list the variant"
    got = variant["image_url"]
    assert got == url, f"product image_url: {got!r}"


def test_order_item_keeps_the_image_url_from_checkout(
    test_database_url, client, fresh_user, monkeypatch, tmp_path
):
    monkeypatch.setenv("CATALOG_IMAGES_DIR", str(tmp_path))
    article, user_id = _article(), fresh_user()
    url = f"/api/catalog/images/{article}.jpg"
    photo = _write_photo(tmp_path, article)
    with connect(test_database_url) as conn:
        _, variant_id = _add_product(conn, add_seller(conn), article, word=_token())
        order_id = _paid_order(conn, user_id, variant_id)

    items = _order_items(client, user_id, order_id)

    assert order_id.startswith("ord_"), order_id
    assert [item["variant_id"] for item in items] == [variant_id]
    got = items[0]["image_url"]
    assert got == url, f"order item image_url: {got!r}"

    photo.unlink()
    assert not photo.exists()
    again = _order_items(client, user_id, order_id)[0]["image_url"]
    assert again == url, "order image_url changed after the file went"


def test_trap_variant_shows_the_real_joggers_photo(
    test_database_url, client, fresh_user, monkeypatch, tmp_path
):
    monkeypatch.setenv("CATALOG_IMAGES_DIR", str(tmp_path))
    assert TRAP_SOURCE_TEXT[31:37] == "cotton"
    with connect(test_database_url) as conn:
        conn.execute("TRUNCATE sellers, products, variants")
        conn.execute("INSERT INTO sellers (seller_id, name) VALUES ('sel_03', 'Seller Three')")
        conn.execute(
            INSERT_PRODUCT, ["prd_0525500", "Test jogger", "Trousers", TRAP_SOURCE_TEXT, "sel_03"]
        )
        conn.execute(INSERT_VARIANT, ["var_0525500003_M", "prd_0525500", "Dark Blue", 4999])
        _write_photo(tmp_path, "0525500003")
        plant_demo_trap(conn)
    user_id = fresh_user()

    source = _variant([_product(client, user_id, "prd_0525500")], "var_0525500003_M")
    trap = _variant([_product(client, user_id, "prd_demo_0525500")], "var_demo_0525500003_M")

    assert source is not None and trap is not None, (source, trap)
    assert source["image_url"] == "/api/catalog/images/0525500003.jpg", source
    got = trap["image_url"]
    assert got == "/api/catalog/images/0525500003.jpg", f"trap image_url: {got!r}"


def test_missing_file_gives_null_image_url(
    test_database_url, client, fresh_user, monkeypatch, tmp_path
):
    monkeypatch.setenv("CATALOG_IMAGES_DIR", str(tmp_path))
    article, word, user_id = _article(), _token(), fresh_user()
    with connect(test_database_url) as conn:
        product_id, variant_id = _add_product(conn, add_seller(conn), article, word=word)
    assert not any(tmp_path.iterdir())

    v = _variant(_search(client, user_id, word), variant_id)
    assert v is not None, "search did not list the variant"
    assert "image_url" in v, "search variant lacks image_url"
    assert v["image_url"] is None, f"search variant image_url: {v['image_url']!r}"

    v = _variant([_product(client, user_id, product_id)], variant_id)
    assert v is not None, "product route did not list the variant"
    assert "image_url" in v, "product variant lacks image_url"
    assert v["image_url"] is None, f"product variant image_url: {v['image_url']!r}"

    with connect(test_database_url) as conn:
        order_id = _paid_order(conn, user_id, variant_id)
    items = _order_items(client, user_id, order_id)
    assert [item["variant_id"] for item in items] == [variant_id]
    got = items[0]["image_url"]
    assert got is None, f"order item image_url: {got!r}"


def test_image_route_serves_the_file_without_a_user(client, monkeypatch, tmp_path):
    monkeypatch.setenv("CATALOG_IMAGES_DIR", str(tmp_path))
    article = _article()
    photo = _write_photo(tmp_path, article)
    assert photo.is_file()
    url = images.image_url(f"var_{article}_M")
    assert url is not None, "no image_url for a variant with a photo"
    path = url.removeprefix("/api")
    assert path == f"/catalog/images/{article}.jpg", path

    r = client.get(path)

    assert r.status_code == 200, f"image route status: {r.status_code}"
    assert r.headers["content-type"].startswith("image/jpeg"), r.headers["content-type"]
    assert r.content == _jpeg(article)


def test_image_route_refuses_a_missing_file(client, monkeypatch, tmp_path):
    monkeypatch.setenv("CATALOG_IMAGES_DIR", str(tmp_path))
    article = _article()
    assert not (tmp_path / article[:3] / f"{article}.jpg").exists()

    r = client.get(f"/catalog/images/{article}.jpg")

    assert r.status_code == 404, r.status_code
    assert _reasons(r) == ["not_found"]


def test_image_route_refuses_a_traversal_name(client, monkeypatch, tmp_path):
    images_dir = tmp_path / "images"
    images_dir.mkdir()
    monkeypatch.setenv("CATALOG_IMAGES_DIR", str(images_dir))
    secret = b"outside the images folder"
    outside = tmp_path / "...jpg"
    outside.write_bytes(secret)
    assert outside.is_file()
    assert (images_dir / ".." / "...jpg").resolve() == outside.resolve()

    r = client.get("/catalog/images/...jpg")
    assert r.status_code == 404, f"traversal served: {r.status_code}"
    assert _reasons(r) == ["not_found"]
    assert r.content != secret

    decoy = images_dir / "not" / "notanimage.jpg"
    decoy.parent.mkdir()
    decoy.write_bytes(b"\xff\xd8decoy")
    assert decoy.is_file()
    r = client.get("/catalog/images/notanimage.jpg")
    assert r.status_code == 404, r.status_code
    assert _reasons(r) == ["not_found"]

    r = client.get("/catalog/images/..%2F...jpg")
    assert r.status_code == 404, r.status_code
    assert r.content != secret


def test_agent_search_results_carry_no_image_url(
    test_database_url, fresh_user, monkeypatch, tmp_path
):
    monkeypatch.setenv("CATALOG_IMAGES_DIR", str(tmp_path))
    article, user_id = _article(), fresh_user()
    color = "Tc" + secrets.token_hex(4)
    _write_photo(tmp_path, article)
    hard = {"category": "T-shirt", "color": [color], "size": "M", "max_price": 20000, "qty": 1}
    with connect(test_database_url) as conn:
        seller_id = add_seller(conn)
        _, variant_id = _add_product(
            conn, seller_id, article, word=_token(), category="T-shirt", color=color
        )
        intent_id = insert_mandate(conn, user_id, slots=[{**slot("slot1"), "hard": hard}])
        conn.execute(
            "UPDATE mandates SET seller_allowlist = %s WHERE intent_id = %s",
            [Jsonb([seller_id]), intent_id],
        )
        fund(conn, user_id, 50000)
    assert images.image_url(variant_id) is not None, "the photo is not there"
    agent = RecordingAgent()

    with TestClient(create_app(test_database_url, agent=agent)) as api:
        r = api.post(f"/intents/{intent_id}/run", headers=as_user(user_id))
        assert r.status_code == 202, r.text
        r = api.get(f"/intents/{intent_id}", headers=as_user(user_id))
        assert r.status_code == 200, r.text
    steps = r.json()["run_events"]

    searched = [
        step
        for step in steps
        if step["accepted"]
        and step["proposal"]["kind"] == "search"
        and _variant(step["results"], variant_id) is not None
    ]
    assert searched, f"no accepted search listed the variant: {steps}"
    histories = [entry for request in agent.requests for entry in request["history"]]
    assert histories, "the agent received no history"
    sent = [step["results"] for step in steps] + [entry["results"] for entry in histories]
    keys = [set(v) for results in sent for product in results for v in product["variants"]]
    assert keys, "no variants to check"
    assert all(k == AGENT_VARIANT_KEYS for k in keys), "agent saw image_url"
