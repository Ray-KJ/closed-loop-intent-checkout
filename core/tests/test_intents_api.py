"""The mandate routes over HTTP: create, parse, edit, register, sign, list and read
(contracts §5, §8, D22, D36-D39).

Every test uses fresh users, so each starts with no mandate and no passkey. "A draft" is
`POST /intents` with the fake LLM answering one valid bounded slot at the clock's time.
"""

import hashlib
import secrets
from datetime import timedelta

import httpx
import psycopg
from conftest import T0
from cryptography.hazmat.primitives.asymmetric import ec
from softauthn import SoftAuthenticator, b64url, b64url_decode

from core.canonical import canonical_json

MANDATE_VIEW_KEYS = {
    "intent_id",
    "user_id",
    "raw_request",
    "mode",
    "slots",
    "max_total",
    "seller_allowlist",
    "expires_at",
    "status",
    "signature",
    "checkout_hash",
    "created_at",
    "expired",
    "watching",
}
DETAIL_KEYS = {
    "mandate",
    "latest_cart",
    "verdict",
    "log",
    "latest_run",
    "run_events",
    "order_id",
    "signing_options",
    "cart_approval_options",
}
REQUEST_OPTION_KEYS = {"challenge", "rpId", "allowCredentials", "userVerification", "timeout"}
SIGNED_FIELDS = (
    "intent_id",
    "user_id",
    "mode",
    "slots",
    "max_total",
    "seller_allowlist",
    "expires_at",
)


def _slot(slot_id: str = "slot1", **hard) -> dict:
    return {
        "id": slot_id,
        "hard": {
            "category": None,
            "color": None,
            "size": None,
            "max_price": 6000,
            "qty": 1,
            **hard,
        },
        "soft": [],
    }


def _as(user_id: str) -> dict:
    return {"X-Demo-User": user_id}


def _refused(status: int, reason: str) -> tuple:
    return (status, {"detail": {"reasons": [reason]}})


def _answer(r) -> tuple:
    try:
        return (r.status_code, r.json())
    except ValueError:
        return (r.status_code, r.text)


def _is_validation_422(r) -> bool:
    try:
        return r.status_code == 422 and isinstance(r.json().get("detail"), list)
    except ValueError:
        return False


def _listed(api, user_id: str) -> list:
    r = api.get("/intents", headers=_as(user_id))
    assert r.status_code == 200, r.text
    return r.json()


def _detail(api, user_id: str, intent_id: str) -> dict:
    r = api.get(f"/intents/{intent_id}", headers=_as(user_id))
    assert r.status_code == 200, r.text
    return r.json()


def _mandate(api, user_id: str, intent_id: str) -> dict:
    return _detail(api, user_id, intent_id)["mandate"]


def _create(api, fake_llm, user_id: str, slots=None, max_total=None, mode="autonomous"):
    fake_llm.status = 200
    fake_llm.body = {"slots": slots or [_slot()], "max_total": max_total}
    return api.post(
        "/intents", headers=_as(user_id), json={"raw_request": "joggers", "mode": mode}
    )


def _draft(api, fake_llm, user_id: str, **kwargs) -> str:
    r = _create(api, fake_llm, user_id, **kwargs)
    assert r.status_code == 201, r.text
    return r.json()["intent_id"]


def _enrol(api, user_id: str, auth: SoftAuthenticator, **attest) -> None:
    begin = api.post("/passkeys/register/begin", headers=_as(user_id))
    assert begin.status_code == 200, begin.text
    r = api.post(
        "/passkeys/register/finish",
        headers=_as(user_id),
        json=auth.attest(begin.json()["challenge"], **attest),
    )
    assert r.status_code == 201, r.text


def _register(api, user_id: str, intent_id: str) -> dict:
    r = api.post(f"/intents/{intent_id}/register", headers=_as(user_id))
    assert r.status_code == 200, r.text
    return r.json()


def _registered(api, fake_llm, user_id: str) -> tuple[str, bytes]:
    """A registered draft and its raw challenge."""
    intent_id = _draft(api, fake_llm, user_id)
    return intent_id, b64url_decode(_register(api, user_id, intent_id)["challenge"])


def _sign(api, user_id: str, intent_id: str, body: dict):
    return api.post(f"/intents/{intent_id}/sign", headers=_as(user_id), json=body)


def _enrolled_registered(api, fake_llm, fresh_user) -> tuple[str, SoftAuthenticator, str, bytes]:
    user_id = fresh_user()
    auth = SoftAuthenticator()
    _enrol(api, user_id, auth)
    intent_id, challenge = _registered(api, fake_llm, user_id)
    return user_id, auth, intent_id, challenge


# POST /intents


def test_create_intent_returns_draft_view(api, fake_llm, fresh_user):
    user_id = fresh_user()
    assert _listed(api, user_id) == []

    r = _create(api, fake_llm, user_id)

    assert r.status_code == 201, r.text
    assert len(fake_llm.requests) == 1
    request = fake_llm.requests[0]
    assert (request.method, request.url.path) == ("POST", "/parse")
    assert httpx.Response(200, content=request.content).json() == {"raw_request": "joggers"}
    view = r.json()
    assert set(view) == MANDATE_VIEW_KEYS
    assert view["user_id"] == user_id
    assert view["status"] == "DRAFT"
    assert view["slots"] == [_slot()]
    assert view["seller_allowlist"] is None
    assert view["created_at"] == "2030-01-01T00:00:00Z"
    assert view["expires_at"] == "2030-01-02T00:00:00Z"
    assert view["signature"] is None
    assert view["checkout_hash"] is None
    assert view["expired"] is False
    assert view["watching"] is False
    assert [m["intent_id"] for m in _listed(api, user_id)] == [view["intent_id"]]


def test_create_intent_rejects_body_user_id(api, fake_llm, fresh_user):
    user_id = fresh_user()
    assert _listed(api, user_id) == []
    fake_llm.body = {"slots": [_slot()], "max_total": None}

    r = api.post(
        "/intents",
        headers=_as(user_id),
        json={"raw_request": "joggers", "mode": "autonomous", "user_id": "usr_01"},
    )

    assert _is_validation_422(r), f"body user_id was not refused: {r.text}"
    assert _listed(api, user_id) == []


def test_create_intent_llm_down_is_503(api, fake_llm, fresh_user):
    user_id = fresh_user()
    fake_llm.error = httpx.ConnectError("refused")

    r = api.post("/intents", headers=_as(user_id), json={"raw_request": "x", "mode": "confirm"})

    assert _answer(r) == _refused(503, "llm_unavailable"), r.text
    assert _listed(api, user_id) == []


def test_create_intent_llm_error_status_is_503(api, fake_llm, fresh_user):
    user_id = fresh_user()
    fake_llm.status = 500
    fake_llm.body = {"slots": [_slot()], "max_total": None}

    r = api.post("/intents", headers=_as(user_id), json={"raw_request": "x", "mode": "confirm"})

    assert _answer(r) == _refused(503, "llm_unavailable"), f"LLM error status was trusted: {r.text}"
    assert _listed(api, user_id) == []


def test_create_intent_llm_bad_shape_is_503(api, fake_llm, fresh_user):
    user_id = fresh_user()
    fake_llm.body = {"slots": "x", "max_total": None}

    r = api.post("/intents", headers=_as(user_id), json={"raw_request": "x", "mode": "confirm"})

    assert _answer(r) == _refused(503, "llm_unavailable"), r.text
    assert _listed(api, user_id) == []


def test_create_intent_fourth_slot_from_parse_is_422(api, fake_llm, fresh_user):
    user_id = fresh_user()
    assert _listed(api, user_id) == []
    slots = [_slot(f"slot{i}") for i in range(1, 5)]

    r = _create(api, fake_llm, user_id, slots=slots)

    assert _answer(r) == (
        422,
        {"detail": {"reasons": ["parse_invalid"], "field": "slots", "value": slots}},
    ), r.text
    assert _listed(api, user_id) == []


def test_create_intent_zero_max_price_from_parse_is_parse_invalid(api, fake_llm, fresh_user):
    user_id = fresh_user()
    assert _listed(api, user_id) == []

    r = _create(api, fake_llm, user_id, slots=[_slot(max_price=0)])

    assert _answer(r) == (
        422,
        {
            "detail": {
                "reasons": ["parse_invalid"],
                "field": "slots[0].hard.max_price",
                "value": 0,
            }
        },
    ), r.text
    assert _listed(api, user_id) == []


def test_create_intent_unknown_colour_from_parse_is_unknown_value(
    api, fake_llm, fresh_user, test_database_url
):
    colour = f"Test Colour {_hex()}"
    _insert_variant(test_database_url, colour)
    user_id = fresh_user()
    assert _listed(api, user_id) == []
    unknown = f"No Such Colour {_hex()}"

    r = _create(api, fake_llm, user_id, slots=[_slot(color=[unknown])])

    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["reasons"] == ["unknown_value"]
    assert detail["field"] == "color"
    assert colour in detail["allowed"]
    assert unknown not in detail["allowed"]
    assert "value" not in detail
    assert _listed(api, user_id) == []


# POST /intents/parse


def test_parse_is_stateless(api, fake_llm, fresh_user):
    user_id = fresh_user()
    assert _listed(api, user_id) == []
    current = {"slots": [_slot()], "max_total": None}
    answer = {"slots": [_slot(max_price=5000)], "max_total": 7000, "reply": "Lower price set."}
    fake_llm.body = answer

    r = api.post(
        "/intents/parse",
        headers=_as(user_id),
        json={"raw_request": "cheaper please", "current": current},
    )

    assert r.status_code == 200, r.text
    assert r.json() == answer
    sent = httpx.Response(200, content=fake_llm.requests[-1].content).json()
    assert sent == {"raw_request": "cheaper please", "current": current}
    assert _listed(api, user_id) == []


def test_parse_llm_down_is_503(api, fake_llm, fresh_user):
    user_id = fresh_user()
    fake_llm.error = httpx.ReadTimeout("slow")

    r = api.post("/intents/parse", headers=_as(user_id), json={"raw_request": "x", "current": None})

    assert _answer(r) == _refused(503, "llm_unavailable"), r.text


# PATCH /intents/{id}


def _patch(api, user_id: str, intent_id: str, body: dict):
    return api.patch(f"/intents/{intent_id}", headers=_as(user_id), json=body)


def test_patch_sets_every_field(api, fake_llm, fresh_user):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)
    slots = [_slot("slot1"), _slot("slot2", max_price=3000)]

    r = _patch(
        api,
        user_id,
        intent_id,
        {
            "slots": slots,
            "max_total": 9000,
            "seller_allowlist": ["sel_b", "sel_a", "sel_b"],
            "expires_at": "2030-01-02T10:00:00.500+08:00",
        },
    )

    assert r.status_code == 200, r.text
    stored = _mandate(api, user_id, intent_id)
    assert stored["slots"] == slots
    assert stored["max_total"] == 9000
    assert stored["seller_allowlist"] == ["sel_a", "sel_b"]
    assert stored["expires_at"] == "2030-01-02T02:00:00Z"


def test_patch_keeps_fields_not_sent(api, fake_llm, fresh_user):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)
    slots = [_slot("slot1", max_price=4000), _slot("slot2")]
    first = _patch(api, user_id, intent_id, {"slots": slots, "max_total": 9000})
    assert first.status_code == 200, first.text

    r = _patch(api, user_id, intent_id, {"expires_at": "2030-01-01T12:00:00Z"})

    assert r.status_code == 200, f"PATCH of expires_at alone was refused: {r.text}"
    stored = _mandate(api, user_id, intent_id)
    assert stored["slots"] == slots
    assert stored["max_total"] == 9000, f"max_total changed though not sent: {stored}"


def test_patch_unknown_key_is_422(api, fake_llm, fresh_user):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)

    r = _patch(api, user_id, intent_id, {"mode": "confirm"})

    assert _is_validation_422(r), r.text
    assert _mandate(api, user_id, intent_id)["mode"] == "autonomous"


def test_patch_unknown_colour_is_unknown_value(api, fake_llm, fresh_user, test_database_url):
    colour = f"Test Colour {_hex()}"
    _insert_variant(test_database_url, colour)
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)
    unknown = f"No Such Colour {_hex()}"

    r = _patch(api, user_id, intent_id, {"slots": [_slot(color=[unknown])]})

    assert r.status_code == 422, f"unknown colour was not unknown_value: {r.text}"
    detail = r.json()["detail"]
    assert isinstance(detail, dict), f"unknown colour was not unknown_value: {r.text}"
    assert detail["reasons"] == ["unknown_value"], f"unknown colour was not unknown_value: {r.text}"
    assert detail["field"] == "color"
    assert colour in detail["allowed"]
    assert unknown not in detail["allowed"]
    assert _mandate(api, user_id, intent_id)["slots"] == [_slot()]


def test_patch_unknown_size_is_unknown_value(api, fake_llm, fresh_user):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)

    r = _patch(api, user_id, intent_id, {"slots": [_slot(size="Medium")]})

    assert _answer(r) == (
        422,
        {"detail": {"reasons": ["unknown_value"], "field": "size", "allowed": _SIZES}},
    ), f"unknown size was not unknown_value: {r.text}"
    assert _mandate(api, user_id, intent_id)["slots"] == [_slot()]


def test_patch_zero_max_total_is_422(api, fake_llm, fresh_user):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id, max_total=8000)

    r = _patch(api, user_id, intent_id, {"max_total": 0})

    assert _is_validation_422(r), f"max_total 0 was not refused: {r.text}"
    assert _mandate(api, user_id, intent_id)["max_total"] == 8000


def test_patch_zero_max_price_is_422(api, fake_llm, fresh_user):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)

    r = _patch(api, user_id, intent_id, {"slots": [_slot(max_price=0)]})

    assert _is_validation_422(r), f"max_price 0 was not refused: {r.text}"
    assert _mandate(api, user_id, intent_id)["slots"] == [_slot()]


def test_patch_fourth_slot_is_422(api, fake_llm, fresh_user):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)

    r = _patch(api, user_id, intent_id, {"slots": [_slot(f"slot{i}") for i in range(1, 5)]})

    assert _is_validation_422(r), r.text
    assert _mandate(api, user_id, intent_id)["slots"] == [_slot()]


def test_patch_expires_too_soon_is_422(api, fake_llm, fresh_user):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)

    r = _patch(api, user_id, intent_id, {"expires_at": "2030-01-01T00:30:00Z"})

    assert _answer(r) == _refused(422, "expires_too_soon"), r.text
    assert _mandate(api, user_id, intent_id)["expires_at"] == "2030-01-02T00:00:00Z"


def test_patch_registered_is_409_not_draft(api, fake_llm, fresh_user):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)
    _register(api, user_id, intent_id)

    r = _patch(api, user_id, intent_id, {"max_total": 9000})

    assert _answer(r) == _refused(409, "not_draft"), (
        f"PATCH on a registered mandate was not 409 not_draft: {r.text}"
    )


def test_patch_expired_draft_is_409_expired(api, fake_llm, fresh_user, clock):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)
    clock.now = T0 + timedelta(hours=25)

    r = _patch(api, user_id, intent_id, {"max_total": 9000})

    assert _answer(r) == _refused(409, "expired"), r.text
    detail = _detail(api, user_id, intent_id)
    assert detail["mandate"]["status"] == "EXPIRED"
    last = detail["log"][-1]
    assert (last["from"], last["to"], last["actor"]) == ("DRAFT", "EXPIRED", "platform_ops")


# Ownership and the list


def test_other_users_mandate_is_404(api, fake_llm, fresh_user):
    user_a, user_b = fresh_user(), fresh_user()
    intent_id = _draft(api, fake_llm, user_a)
    before = _mandate(api, user_a, intent_id)
    not_found = _refused(404, "not_found")

    seen = api.get(f"/intents/{intent_id}", headers=_as(user_b))
    assert _answer(seen) == not_found, f"another user's mandate was shown: {seen.text}"
    patched = _patch(api, user_b, intent_id, {"max_total": 9000})
    assert _answer(patched) == not_found, patched.text
    registered = api.post(f"/intents/{intent_id}/register", headers=_as(user_b))
    assert _answer(registered) == not_found, registered.text
    signed = _sign(api, user_b, intent_id, SoftAuthenticator().sign(b"\0" * 32))
    assert _answer(signed) == not_found, signed.text

    assert _mandate(api, user_a, intent_id) == before


def test_list_intents_only_callers(api, fake_llm, fresh_user):
    user_a, user_b = fresh_user(), fresh_user()
    mine = _draft(api, fake_llm, user_a)
    _draft(api, fake_llm, user_b)

    listed = [m["intent_id"] for m in _listed(api, user_a)]

    assert listed == [mine], f"another user's mandate was listed: {listed}"


def test_list_intents_newest_first(api, fake_llm, fresh_user, clock):
    user_id = fresh_user()
    made = {}
    for hours in (2, 1, 3):
        clock.now = T0 + timedelta(hours=hours)
        made[hours] = _draft(api, fake_llm, user_id)

    listed = [m["intent_id"] for m in _listed(api, user_id)]

    assert listed == [made[3], made[2], made[1]], f"mandates not newest first: {listed}"


# expired, watching and the options fields


def test_expired_flag_true_at_instant(api, fake_llm, fresh_user, clock):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)
    clock.now = T0 + timedelta(hours=24) - timedelta(seconds=1)
    assert _listed(api, user_id)[0]["expired"] is False
    assert _mandate(api, user_id, intent_id)["expired"] is False

    clock.now = T0 + timedelta(hours=24)
    listed = _listed(api, user_id)[0]
    read = _mandate(api, user_id, intent_id)

    assert (listed["expired"], read["expired"]) == (True, True), (
        f"not expired at the exact instant: {listed}, {read}"
    )
    assert (listed["status"], read["status"]) == ("DRAFT", "DRAFT")


def test_expired_flag_false_once_terminal(api, fake_llm, fresh_user, clock):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)
    clock.now = T0 + timedelta(hours=25)
    r = api.post(f"/intents/{intent_id}/register", headers=_as(user_id))
    assert _answer(r) == _refused(409, "expired"), r.text

    listed = _listed(api, user_id)[0]

    assert listed["status"] == "EXPIRED"
    assert listed["expired"] is False, f"terminal mandate shown as expired: {listed}"


def test_approved_without_runs_is_not_watching(api, fake_llm, fresh_user):
    user_id, auth, intent_id, challenge = _enrolled_registered(api, fake_llm, fresh_user)
    signed = _sign(api, user_id, intent_id, auth.sign(challenge))
    assert signed.status_code == 200, signed.text

    listed = _listed(api, user_id)[0]
    detail = _detail(api, user_id, intent_id)

    assert listed["status"] == "APPROVED"
    assert listed["watching"] is False
    assert detail["mandate"]["watching"] is False
    assert detail["cart_approval_options"] is None


# POST /intents/{id}/register and the detail


def test_register_returns_request_options(api, fake_llm, fresh_user):
    user_id = fresh_user()
    auth = SoftAuthenticator()
    _enrol(api, user_id, auth)
    intent_id = _draft(api, fake_llm, user_id)
    stored = _mandate(api, user_id, intent_id)

    options = _register(api, user_id, intent_id)

    assert set(options) == REQUEST_OPTION_KEYS
    signed = {key: stored[key] for key in SIGNED_FIELDS}
    assert options["challenge"] == b64url(hashlib.sha256(canonical_json(signed)).digest())
    assert options["rpId"] == "localhost"
    assert options["allowCredentials"] == [
        {"type": "public-key", "id": auth.credential_id, "transports": ["internal", "hybrid"]}
    ]
    assert options["userVerification"] == "required"
    assert isinstance(options["timeout"], int)
    assert _mandate(api, user_id, intent_id)["status"] == "REGISTERED"


def test_register_options_omit_null_transports(api, fake_llm, fresh_user):
    user_id = fresh_user()
    auth = SoftAuthenticator()
    _enrol(api, user_id, auth, transports=[])
    intent_id = _draft(api, fake_llm, user_id)

    allow = _register(api, user_id, intent_id)["allowCredentials"]

    assert len(allow) == 1
    assert "transports" not in allow[0], f"null transports were sent: {allow}"


def test_register_unbounded_is_422(api, fake_llm, fresh_user):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id, slots=[_slot(max_price=None)], max_total=None)

    r = api.post(f"/intents/{intent_id}/register", headers=_as(user_id))

    assert _answer(r) == _refused(422, "unbounded"), r.text
    assert _mandate(api, user_id, intent_id)["status"] == "DRAFT"


def test_register_twice_is_409_not_allowed(api, fake_llm, fresh_user):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)
    _register(api, user_id, intent_id)

    r = api.post(f"/intents/{intent_id}/register", headers=_as(user_id))

    assert _answer(r) == _refused(409, "not_allowed"), r.text


def test_detail_carries_signing_options_when_registered(api, fake_llm, fresh_user):
    user_id = fresh_user()
    _enrol(api, user_id, SoftAuthenticator())
    intent_id = _draft(api, fake_llm, user_id)
    options = _register(api, user_id, intent_id)

    detail = _detail(api, user_id, intent_id)

    assert set(detail) == DETAIL_KEYS
    assert detail["signing_options"] == options
    assert detail["cart_approval_options"] is None
    assert detail["latest_cart"] is None
    assert detail["verdict"] is None
    assert detail["latest_run"] is None
    assert detail["order_id"] is None
    assert detail["run_events"] == []
    assert detail["log"] == [
        {
            "intent_id": intent_id,
            "from": None,
            "to": "DRAFT",
            "actor": "user",
            "reason": "created",
            "at": "2030-01-01T00:00:00Z",
        },
        {
            "intent_id": intent_id,
            "from": "DRAFT",
            "to": "REGISTERED",
            "actor": "user",
            "reason": "registered",
            "at": "2030-01-01T00:00:00Z",
        },
    ]


def test_detail_no_signing_options_for_draft(api, fake_llm, fresh_user):
    user_id = fresh_user()
    intent_id = _draft(api, fake_llm, user_id)
    detail = _detail(api, user_id, intent_id)
    assert detail["mandate"]["status"] == "DRAFT"
    assert detail["mandate"]["expired"] is False

    options = detail["signing_options"]

    assert options is None, f"draft has signing options: {options}"


def test_detail_signing_options_null_when_expired(api, fake_llm, fresh_user, clock):
    user_id = fresh_user()
    intent_id, _ = _registered(api, fake_llm, user_id)
    clock.now = T0 + timedelta(hours=24) - timedelta(seconds=1)
    assert _detail(api, user_id, intent_id)["signing_options"] is not None

    clock.now = T0 + timedelta(hours=24)
    detail = _detail(api, user_id, intent_id)

    assert detail["mandate"]["expired"] is True
    assert detail["signing_options"] is None, (
        f"expired mandate has signing options: {detail['signing_options']}"
    )


# POST /intents/{id}/sign


def _status(api, user_id: str, intent_id: str) -> str:
    return _mandate(api, user_id, intent_id)["status"]


def test_sign_approves_mandate(api, fake_llm, fresh_user):
    user_id, auth, intent_id, challenge = _enrolled_registered(api, fake_llm, fresh_user)
    body = auth.sign(challenge)

    r = _sign(api, user_id, intent_id, body)

    assert r.status_code == 200, r.text
    assert r.json()["status"] == "APPROVED"
    detail = _detail(api, user_id, intent_id)
    assert detail["mandate"]["signature"] == body, f"signature not stored: {detail['mandate']}"
    assert detail["mandate"]["status"] == "APPROVED"
    assert detail["signing_options"] is None
    last = detail["log"][-1]
    assert (last["from"], last["to"], last["actor"]) == ("REGISTERED", "APPROVED", "user")


def test_sign_without_uv_is_uv_required(api, fake_llm, fresh_user):
    user_id, auth, intent_id, challenge = _enrolled_registered(api, fake_llm, fresh_user)

    r = _sign(api, user_id, intent_id, auth.sign(challenge, uv=False))

    assert _answer(r) == _refused(422, "uv_required"), (
        f"assertion without UV was not uv_required: {r.text}"
    )
    stored = _mandate(api, user_id, intent_id)
    assert (stored["status"], stored["signature"]) == ("REGISTERED", None)


def test_sign_with_other_users_passkey_is_wrong_user(api, fake_llm, fresh_user):
    user_a, auth_a, intent_id, challenge = _enrolled_registered(api, fake_llm, fresh_user)
    user_b, auth_b = fresh_user(), SoftAuthenticator()
    _enrol(api, user_b, auth_b)

    r = _sign(api, user_a, intent_id, auth_b.sign(challenge))

    assert _answer(r) == _refused(422, "wrong_user"), (
        f"another user's passkey was not wrong_user: {r.text}"
    )
    assert _status(api, user_a, intent_id) == "REGISTERED"


def _two_registered(api, fake_llm, fresh_user):
    user_id = fresh_user()
    auth = SoftAuthenticator()
    _enrol(api, user_id, auth)
    first = _registered(api, fake_llm, user_id)
    second = _registered(api, fake_llm, user_id)
    return user_id, auth, first, second


def test_sign_count_lower_is_regressed(api, fake_llm, fresh_user):
    user_id, auth, (m1, c1), (m2, c2) = _two_registered(api, fake_llm, fresh_user)
    first = _sign(api, user_id, m1, auth.sign(c1, sign_count=5))
    assert first.status_code == 200, first.text

    r = _sign(api, user_id, m2, auth.sign(c2, sign_count=3))

    assert _answer(r) == _refused(422, "sign_count_regressed"), (
        f"lower sign count was not sign_count_regressed: {r.text}"
    )


def test_sign_count_equal_after_stored_is_regressed(api, fake_llm, fresh_user):
    user_id, auth, (m1, c1), (m2, c2) = _two_registered(api, fake_llm, fresh_user)
    first = _sign(api, user_id, m1, auth.sign(c1, sign_count=5))
    assert first.status_code == 200, first.text

    r = _sign(api, user_id, m2, auth.sign(c2, sign_count=5))

    assert _answer(r) == _refused(422, "sign_count_regressed"), (
        f"equal sign count was accepted: {r.text}"
    )


def test_sign_count_zero_twice_is_accepted(api, fake_llm, fresh_user):
    user_id, auth, (m1, c1), (m2, c2) = _two_registered(api, fake_llm, fresh_user)

    first = _sign(api, user_id, m1, auth.sign(c1, sign_count=0))
    second = _sign(api, user_id, m2, auth.sign(c2, sign_count=0))

    assert first.status_code == 200, f"zero sign counts were not accepted: {first.text}"
    assert second.status_code == 200, f"zero sign counts were not accepted: {second.text}"


def _refused_verification(api, fake_llm, fresh_user, **sign):
    user_id, auth, intent_id, challenge = _enrolled_registered(api, fake_llm, fresh_user)
    r = _sign(api, user_id, intent_id, auth.sign(challenge, **sign))
    assert _answer(r) == _refused(422, "verification_failed"), r.text
    assert _status(api, user_id, intent_id) == "REGISTERED"


def test_sign_wrong_origin_is_verification_failed(api, fake_llm, fresh_user):
    _refused_verification(api, fake_llm, fresh_user, origin="http://127.0.0.1:5173")


def test_sign_wrong_rp_id_is_verification_failed(api, fake_llm, fresh_user):
    _refused_verification(api, fake_llm, fresh_user, rp_id="example.com")


def test_sign_wrong_type_is_verification_failed(api, fake_llm, fresh_user):
    _refused_verification(api, fake_llm, fresh_user, type_="webauthn.create")


def test_sign_without_up_is_verification_failed(api, fake_llm, fresh_user):
    _refused_verification(api, fake_llm, fresh_user, up=False)


def test_sign_bad_signature_is_verification_failed(api, fake_llm, fresh_user):
    _refused_verification(api, fake_llm, fresh_user, key=ec.generate_private_key(ec.SECP256R1()))


def test_sign_over_other_challenge_is_verification_failed(api, fake_llm, fresh_user):
    user_id, auth, (m1, _), (m2, c2) = _two_registered(api, fake_llm, fresh_user)

    r = _sign(api, user_id, m1, auth.sign(c2))

    assert _answer(r) == _refused(422, "verification_failed"), r.text
    assert _status(api, user_id, m1) == "REGISTERED"


def test_sign_unknown_credential_is_verification_failed(api, fake_llm, fresh_user):
    user_id, _, intent_id, challenge = _enrolled_registered(api, fake_llm, fresh_user)

    r = _sign(api, user_id, intent_id, SoftAuthenticator().sign(challenge))

    assert _answer(r) == _refused(422, "verification_failed"), (
        f"unknown credential was not verification_failed: {r.text}"
    )
    assert _status(api, user_id, intent_id) == "REGISTERED"


def test_sign_draft_is_409_not_allowed(api, fake_llm, fresh_user):
    user_id = fresh_user()
    auth = SoftAuthenticator()
    _enrol(api, user_id, auth)
    intent_id = _draft(api, fake_llm, user_id)

    r = _sign(api, user_id, intent_id, auth.sign(b"\0" * 32))

    assert _answer(r) == _refused(409, "not_allowed"), (
        f"sign on a draft was not 409 not_allowed: {r.text}"
    )
    assert _status(api, user_id, intent_id) == "DRAFT"


def test_sign_expired_is_409_expired(api, fake_llm, fresh_user, clock):
    user_id, auth, intent_id, challenge = _enrolled_registered(api, fake_llm, fresh_user)
    clock.now = T0 + timedelta(hours=25)

    r = _sign(api, user_id, intent_id, auth.sign(challenge))

    assert _answer(r) == _refused(409, "expired"), r.text
    status = _status(api, user_id, intent_id)
    assert status == "EXPIRED", f"expired mandate not stored as EXPIRED at sign: {status}"


_SIZES = ["XS", "S", "M", "L", "XL"]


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
