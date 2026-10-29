"""Mandate rules that match the LLM service's agent request (C36, contracts §1): `PATCH
/intents/{id}` refuses a category outside Trousers/T-shirt/Dress and a blank soft text, soft
id, slot id or seller name, so a mandate Core holds can always be sent to `/agent/step`.

Each test makes a DRAFT for a fresh user from VALID_SLOT through `POST /intents` (the fake
LLM's `/parse` answers it), checks the draft holds it, sends one refused PATCH, checks the
422 names the field and nothing was written, then sends a valid PATCH as a control. Blank
values are whitespace only, so a rule that checks only for `""` fails.
"""

import copy

VALID_SLOT = {
    "id": "slot1",
    "hard": {"category": "T-shirt", "color": None, "size": "M", "max_price": None, "qty": 1},
    "soft": [{"id": "s1", "text": "cotton"}],
}


def _as(user_id: str) -> dict:
    return {"X-Demo-User": user_id}


def _draft(api, fake_llm, user_id: str) -> str:
    fake_llm.status = 200
    fake_llm.body = {"slots": [VALID_SLOT], "max_total": None}
    r = api.post("/intents", headers=_as(user_id), json={"raw_request": "a tee", "mode": "confirm"})
    assert r.status_code == 201, "draft not created"
    return r.json()["intent_id"]


def _mandate(api, user_id: str, intent_id: str) -> dict:
    r = api.get(f"/intents/{intent_id}", headers=_as(user_id))
    assert r.status_code == 200, r.text
    return r.json()["mandate"]


def _held(mandate: dict) -> tuple:
    return (mandate["slots"], mandate["seller_allowlist"])


def _slot(*, slot_id: str = "slot1", category: str = "T-shirt", soft=None) -> dict:
    slot = copy.deepcopy(VALID_SLOT)
    slot["id"] = slot_id
    slot["hard"]["category"] = category
    if soft is not None:
        slot["soft"] = soft
    return slot


def _refused(api, fake_llm, fresh_user, body: dict, loc: list, message: str, control: dict):
    """The shared order: draft, refused PATCH, nothing written, valid control PATCH."""
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)
    before = _held(_mandate(api, user_id, intent_id))
    assert before == ([VALID_SLOT], None), "draft is not VALID_SLOT"

    r = api.patch(f"/intents/{intent_id}", headers=_as(user_id), json=body)

    assert r.status_code == 422, message
    assert r.json()["detail"][0]["loc"] == loc, "refusal came from another field"
    assert _held(_mandate(api, user_id, intent_id)) == before, "refused PATCH wrote"
    ok = api.patch(f"/intents/{intent_id}", headers=_as(user_id), json=control)
    assert ok.status_code == 200, "valid value refused"


def test_patch_refuses_category_outside_the_three(api, fake_llm, fresh_user):
    _refused(
        api,
        fake_llm,
        fresh_user,
        {"slots": [_slot(category="Shoes")]},
        ["body", "slots", 0, "hard", "category"],
        "category outside the three was accepted",
        {"slots": [_slot(category="Dress")]},
    )


def test_patch_refuses_blank_soft_text(api, fake_llm, fresh_user):
    _refused(
        api,
        fake_llm,
        fresh_user,
        {"slots": [_slot(soft=[{"id": "s1", "text": "  "}])]},
        ["body", "slots", 0, "soft", 0, "text"],
        "blank soft text was accepted",
        {"slots": [_slot(soft=[{"id": "s1", "text": "linen"}])]},
    )


def test_patch_refuses_blank_soft_id(api, fake_llm, fresh_user):
    _refused(
        api,
        fake_llm,
        fresh_user,
        {"slots": [_slot(soft=[{"id": "  ", "text": "cotton"}])]},
        ["body", "slots", 0, "soft", 0, "id"],
        "blank soft id was accepted",
        {"slots": [_slot(soft=[{"id": "s2", "text": "cotton"}])]},
    )


def test_patch_refuses_blank_slot_id(api, fake_llm, fresh_user):
    _refused(
        api,
        fake_llm,
        fresh_user,
        {"slots": [_slot(slot_id="  ")]},
        ["body", "slots", 0, "id"],
        "blank slot id was accepted",
        {"slots": [_slot(slot_id="slot2")]},
    )


def test_patch_refuses_blank_seller_name(api, fake_llm, fresh_user):
    _refused(
        api,
        fake_llm,
        fresh_user,
        {"seller_allowlist": ["sel_03", "  "]},
        ["body", "seller_allowlist"],
        "blank seller name was accepted",
        {"seller_allowlist": ["sel_03"]},
    )
