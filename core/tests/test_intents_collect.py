"""POST /intents/collect: the chat's catalog-aware collection route (contracts §5, C34 c).

Every test runs as a fresh user against the fake LLM. A test that expects a refusal first
sets a valid answer, so with its rule gone the request succeeds instead of failing for
another reason. Each refusal body has exactly one fault.
"""

import json
import secrets

import httpx
import psycopg


def _as(user_id: str) -> dict:
    return {"X-Demo-User": user_id}


def _is_validation_422(r) -> bool:
    try:
        return r.status_code == 422 and isinstance(r.json().get("detail"), list)
    except ValueError:
        return False


def _listed(api, user_id: str) -> list:
    r = api.get("/intents", headers=_as(user_id))
    assert r.status_code == 200, r.text
    return r.json()


def _hex() -> str:
    return secrets.token_hex(8)


def _insert_variant(url: str, colour: str) -> None:
    """One seller, product and variant whose colour no other row has."""
    tag = _hex()
    with psycopg.connect(url, connect_timeout=3, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO sellers (seller_id, name) VALUES (%s, %s)", [f"sel_t{tag}", "Test"]
        )
        conn.execute(
            "INSERT INTO products (product_id, prod_name, category, index_group, detail_desc,"
            " seller_id) VALUES (%s, 'Test joggers', 'Trousers', 'Divided', 'Test', %s)",
            [f"prd_t{tag}", f"sel_t{tag}"],
        )
        conn.execute(
            "INSERT INTO variants (variant_id, product_id, color, size, price, stock)"
            " VALUES (%s, %s, %s, 'M', 4000, 1)",
            [f"var_t{tag}", f"prd_t{tag}", colour],
        )


def _sent(fake_llm) -> dict:
    """The JSON body of the last request the fake LLM received."""
    return json.loads(fake_llm.requests[-1].content)


def _slot(slot_id: str = "slot1", soft=None, **hard) -> dict:
    """A valid chat slot."""
    return {
        "id": slot_id,
        "hard": {
            "category": "Trousers",
            "color": ["Black"],
            "size": "M",
            "max_price": 6000,
            "qty": 1,
            **hard,
        },
        "soft": [] if soft is None else soft,
    }


def _body(**over) -> dict:
    """A valid flat collect body."""
    return {
        "raw_request": "black trousers",
        "current": {"slots": [_slot()], "max_total": None},
        "confirmed_fields": [],
        "pending_switch": False,
        **over,
    }


def _current(*slots, max_total=None) -> dict:
    return {"slots": list(slots), "max_total": max_total}


def _result(**over) -> dict:
    """A valid collection result: one slot whose quantity is not answered yet."""
    return {
        "draft": {"slots": [_slot(qty=None)], "max_total": None},
        "status": "needs_input",
        "confirmed_fields": [],
        "missing_fields": ["slot1.hard.qty"],
        "reply": "How many pairs would you like?",
        **over,
    }


def _post(api, user_id: str, body: dict):
    return api.post("/intents/collect", headers=_as(user_id), json=body)


def _assert_refused(api, fake_llm, fresh_user, body: dict) -> None:
    fake_llm.body = _result()
    r = _post(api, fresh_user(), body)
    assert r.status_code == 422, r.text
    assert _is_validation_422(r), r.text
    assert fake_llm.requests == []


def _llm_unavailable(r) -> None:
    assert r.status_code == 503, r.text
    assert r.json() == {"detail": {"reasons": ["llm_unavailable"]}}


# --- relaying and what is sent


def test_collect_relays_result_and_stores_nothing(api, fake_llm, fresh_user):
    user = fresh_user()
    assert _listed(api, user) == []
    assert fake_llm.requests == []
    answer = _result(
        draft={"slots": [_slot(qty=2)], "max_total": 12000},
        status="needs_input",
        confirmed_fields=["slot1.hard.category", "max_total"],
        missing_fields=["slot1.hard.size"],
        reply="Which size?",
    )
    fake_llm.body = answer
    current = _current(_slot(qty=1, soft=[{"id": "s1", "text": "cotton"}]), max_total=12000)
    confirmed = ["slot1.hard.category", "max_total"]
    body = _body(current=current, confirmed_fields=confirmed, pending_switch=True)
    r = _post(api, user, body)
    assert r.status_code == 200, r.text
    assert r.json() == answer
    assert len(fake_llm.requests) == 1
    assert fake_llm.requests[0].method == "POST"
    assert fake_llm.requests[0].url.path == "/parse"
    sent = _sent(fake_llm)
    assert sent["raw_request"] == body["raw_request"]
    assert sent["current"] == current
    assert sent["confirmed_fields"] == confirmed
    assert sent["pending_switch"] is True
    assert _listed(api, user) == []


def test_collect_sends_collect_mode(api, fake_llm, fresh_user):
    fake_llm.body = _result()
    r = _post(api, fresh_user(), _body())
    assert r.status_code == 200, r.text
    assert _sent(fake_llm).get("mode") == "collect"


def test_collect_sends_catalog_options(api, fake_llm, fresh_user, test_database_url):
    user = fresh_user()
    colour = f"Test Colour {_hex()}"
    _insert_variant(test_database_url, colour)
    options = api.get("/catalog/options", headers=_as(user))
    assert options.status_code == 200, options.text
    expected = options.json()
    assert colour in expected["colors"]
    fake_llm.body = _result()
    r = _post(api, user, _body())
    assert r.status_code == 200, r.text
    assert _sent(fake_llm).get("catalog_options") == expected


def test_collect_accepts_null_quantity(api, fake_llm, fresh_user):
    fake_llm.body = _result()
    r = _post(api, fresh_user(), _body(current=_current(_slot(qty=None))))
    assert r.status_code == 200, r.text
    assert _sent(fake_llm)["current"]["slots"][0]["hard"]["qty"] is None
    assert r.json()["draft"]["slots"][0]["hard"]["qty"] is None


# --- the body's shape and confirmations


def test_collect_refuses_collection_wrapper(api, fake_llm, fresh_user):
    body = _body(collection={"confirmed_fields": [], "pending_switch": False})
    _assert_refused(api, fake_llm, fresh_user, body)


def test_collect_refuses_size_allowlist_in_request(api, fake_llm, fresh_user):
    current = _current(_slot(size=None, size_allowlist=["M", "S"]))
    _assert_refused(api, fake_llm, fresh_user, _body(current=current))


def test_collect_refuses_duplicate_confirmation(api, fake_llm, fresh_user):
    body = _body(confirmed_fields=["max_total", "max_total"])
    _assert_refused(api, fake_llm, fresh_user, body)


def test_collect_refuses_unknown_confirmation_path(api, fake_llm, fresh_user):
    body = _body(current=_current(_slot("slot1")), confirmed_fields=["slot2.hard.color"])
    _assert_refused(api, fake_llm, fresh_user, body)


# --- caller and LLM failures


def test_collect_unknown_user_is_401(api, fake_llm):
    fake_llm.body = _result()
    r = _post(api, f"usr_nobody_{_hex()}", _body())
    assert r.status_code == 401, r.text
    assert r.json() == {"detail": {"reasons": ["unknown_user"]}}
    assert fake_llm.requests == []


def test_collect_llm_down_is_503(api, fake_llm, fresh_user):
    fake_llm.error = httpx.ConnectError("connection refused")
    _llm_unavailable(_post(api, fresh_user(), _body()))


def test_collect_llm_error_status_is_503(api, fake_llm, fresh_user):
    fake_llm.status = 500
    fake_llm.body = _result()
    _llm_unavailable(_post(api, fresh_user(), _body()))


def test_collect_llm_unknown_status_is_503(api, fake_llm, fresh_user):
    fake_llm.body = _result(status="approved")
    _llm_unavailable(_post(api, fresh_user(), _body()))


def test_collect_llm_size_allowlist_is_503(api, fake_llm, fresh_user):
    slot = _slot(qty=None, size=None, size_allowlist=["M", "S"])
    fake_llm.body = _result(draft={"slots": [slot], "max_total": None})
    _llm_unavailable(_post(api, fresh_user(), _body()))


# --- the fixed input rules, one fault each


def test_collect_refuses_blank_request(api, fake_llm, fresh_user):
    _assert_refused(api, fake_llm, fresh_user, _body(raw_request="   "))


def test_collect_refuses_fourth_slot(api, fake_llm, fresh_user):
    current = _current(*(_slot(f"slot{i}") for i in range(1, 5)))
    _assert_refused(api, fake_llm, fresh_user, _body(current=current))


def test_collect_refuses_duplicate_slot_ids(api, fake_llm, fresh_user):
    current = _current(_slot("slot1"), _slot("slot1"))
    _assert_refused(api, fake_llm, fresh_user, _body(current=current))


def test_collect_refuses_blank_slot_id(api, fake_llm, fresh_user):
    body = _body(current=_current(_slot("  ")), confirmed_fields=[])
    _assert_refused(api, fake_llm, fresh_user, body)


def test_collect_refuses_duplicate_soft_ids(api, fake_llm, fresh_user):
    soft = [{"id": "s1", "text": "cotton"}, {"id": "s1", "text": "loose"}]
    _assert_refused(api, fake_llm, fresh_user, _body(current=_current(_slot(soft=soft))))


def test_collect_refuses_blank_soft_id(api, fake_llm, fresh_user):
    soft = [{"id": " ", "text": "cotton"}]
    _assert_refused(api, fake_llm, fresh_user, _body(current=_current(_slot(soft=soft))))


def test_collect_refuses_blank_soft_text(api, fake_llm, fresh_user):
    soft = [{"id": "s1", "text": " "}]
    _assert_refused(api, fake_llm, fresh_user, _body(current=_current(_slot(soft=soft))))


def test_collect_refuses_empty_color_list(api, fake_llm, fresh_user):
    _assert_refused(api, fake_llm, fresh_user, _body(current=_current(_slot(color=[]))))


def test_collect_refuses_blank_color_name(api, fake_llm, fresh_user):
    current = _current(_slot(color=["Black", " "]))
    _assert_refused(api, fake_llm, fresh_user, _body(current=current))


def test_collect_refuses_unknown_category(api, fake_llm, fresh_user):
    current = _current(_slot(category="Shoes"))
    _assert_refused(api, fake_llm, fresh_user, _body(current=current))


def test_collect_refuses_unknown_size(api, fake_llm, fresh_user):
    _assert_refused(api, fake_llm, fresh_user, _body(current=_current(_slot(size="XXL"))))


def test_collect_refuses_zero_quantity(api, fake_llm, fresh_user):
    _assert_refused(api, fake_llm, fresh_user, _body(current=_current(_slot(qty=0))))


def test_collect_refuses_zero_max_price(api, fake_llm, fresh_user):
    current = _current(_slot(max_price=0, qty=1))
    _assert_refused(api, fake_llm, fresh_user, _body(current=current))


def test_collect_refuses_unsafe_max_total(api, fake_llm, fresh_user):
    current = _current(_slot(), max_total=9007199254740992)
    _assert_refused(api, fake_llm, fresh_user, _body(current=current))


def test_collect_accepts_every_confirmable_field(api, fake_llm, fresh_user):
    fake_llm.body = _result()
    assert fake_llm.requests == []
    confirmed = [
        "max_total",
        "slot1.hard.max_price",
        "slot1.hard.qty",
        "slot1.hard.size",
        "slot1.hard.color",
        "slot1.hard.category",
    ]
    body = _body(current=_current(_slot(), max_total=12000), confirmed_fields=confirmed)
    r = _post(api, fresh_user(), body)
    assert r.status_code == 200, r.text
    assert _sent(fake_llm)["confirmed_fields"] == confirmed
