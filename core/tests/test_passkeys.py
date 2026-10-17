"""Passkey enrolment and the caller check (D27, contracts §5, §8).

Every test uses fresh users, so each starts with no passkey; "first asserts" checks that
before acting, so no test passes on leftovers. The software authenticator (softauthn)
stands in for the browser and the platform authenticator.
"""

import secrets
from datetime import timedelta

import psycopg
from conftest import T0
from softauthn import SoftAuthenticator, b64url, b64url_decode


def _as(user_id: str) -> dict:
    return {"X-Demo-User": user_id}


def _refused(status: int, reason: str) -> tuple:
    return (status, {"detail": {"reasons": [reason]}})


def _answer(r) -> tuple:
    try:
        return (r.status_code, r.json())
    except ValueError:
        return (r.status_code, r.text)


def _listed(api, user_id: str) -> list:
    r = api.get("/passkeys", headers=_as(user_id))
    assert r.status_code == 200, r.text
    return r.json()


def _begin(api, user_id: str) -> dict:
    r = api.post("/passkeys/register/begin", headers=_as(user_id))
    assert r.status_code == 200, r.text
    return r.json()


def _finish(api, user_id: str, response: dict):
    return api.post("/passkeys/register/finish", headers=_as(user_id), json=response)


def _enrol(api, user_id: str, auth: SoftAuthenticator, **attest) -> None:
    options = _begin(api, user_id)
    r = _finish(api, user_id, auth.attest(options["challenge"], **attest))
    assert r.status_code == 201, r.text


def test_unknown_user_is_401(api, test_database_url):
    user_id = "usr_t" + secrets.token_hex(8)
    with psycopg.connect(test_database_url, connect_timeout=3) as conn:
        row = conn.execute("SELECT 1 FROM users WHERE user_id = %s", [user_id]).fetchone()
    assert row is None

    r = api.get("/passkeys", headers=_as(user_id))

    assert _answer(r) == _refused(401, "unknown_user"), f"unknown user was let in: {r.text}"


def test_missing_user_header_is_401(api):
    r = api.get("/passkeys")

    assert _answer(r) == _refused(401, "unknown_user"), r.text


def test_seeded_demo_users_are_known(api):
    for user_id in ("usr_01", "usr_02", "usr_03"):
        r = api.get("/passkeys", headers=_as(user_id))
        assert r.status_code == 200, f"{user_id}: {r.text}"


def test_begin_returns_creation_options(api, fresh_user):
    user_id = fresh_user("Robin")
    assert _listed(api, user_id) == []

    options = _begin(api, user_id)

    assert set(options) == {
        "rp",
        "user",
        "challenge",
        "pubKeyCredParams",
        "excludeCredentials",
        "authenticatorSelection",
        "attestation",
        "timeout",
    }
    assert options["rp"]["id"] == "localhost"
    assert set(options["rp"]) == {"id", "name"}
    assert set(options["user"]) == {"id", "name", "displayName"}
    assert b64url_decode(options["user"]["id"]) == user_id.encode()
    assert options["user"]["displayName"] == "Robin"
    assert len(b64url_decode(options["challenge"])) == 32
    assert [p["alg"] for p in options["pubKeyCredParams"]] == [-7, -257]
    assert all(p["type"] == "public-key" for p in options["pubKeyCredParams"])
    assert options["excludeCredentials"] == []
    assert options["authenticatorSelection"] == {"userVerification": "required"}
    assert options["attestation"] == "none"
    assert isinstance(options["timeout"], int)


def test_finish_stores_the_passkey(api, fresh_user):
    user_id = fresh_user()
    assert _listed(api, user_id) == []
    auth = SoftAuthenticator()
    options = _begin(api, user_id)

    r = _finish(api, user_id, auth.attest(options["challenge"]))

    assert r.status_code == 201, r.text
    assert r.json() == {"credential_id": auth.credential_id, "created_at": "2030-01-01T00:00:00Z"}
    assert _listed(api, user_id) == [
        {
            "credential_id": auth.credential_id,
            "transports": ["internal", "hybrid"],
            "created_at": "2030-01-01T00:00:00Z",
        }
    ]


def test_begin_refused_when_enrolled(api, fresh_user):
    user_id = fresh_user()
    _enrol(api, user_id, SoftAuthenticator())
    assert len(_listed(api, user_id)) == 1

    r = api.post("/passkeys/register/begin", headers=_as(user_id))

    assert _answer(r) == _refused(409, "already_enrolled"), (
        f"second enrolment was not refused: {r.text}"
    )


def test_finish_when_enrolled_meanwhile_is_already_enrolled(api, fresh_user, test_database_url):
    user_id = fresh_user()
    options = _begin(api, user_id)
    inserted = b64url(secrets.token_bytes(16))
    with psycopg.connect(test_database_url, connect_timeout=3, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO passkey_credentials"
            " (credential_id, user_id, public_key, sign_count, transports, created_at)"
            " VALUES (%s, %s, %s, 0, NULL, %s)",
            [inserted, user_id, b"\x00", T0],
        )
    assert [p["credential_id"] for p in _listed(api, user_id)] == [inserted]

    r = _finish(api, user_id, SoftAuthenticator().attest(options["challenge"]))

    assert _answer(r) == _refused(409, "already_enrolled"), (
        f"finish for an enrolled user was not refused: {r.text}"
    )
    assert [p["credential_id"] for p in _listed(api, user_id)] == [inserted]


def test_finish_twice_is_challenge_expired(api, fresh_user):
    user_id = fresh_user()
    auth = SoftAuthenticator()
    response = auth.attest(_begin(api, user_id)["challenge"])
    first = _finish(api, user_id, response)
    assert first.status_code == 201, first.text

    r = _finish(api, user_id, response)

    assert _answer(r) == _refused(422, "challenge_expired"), f"challenge was used twice: {r.text}"


def test_failed_finish_uses_up_the_challenge(api, fresh_user):
    user_id = fresh_user()
    auth = SoftAuthenticator()
    challenge = _begin(api, user_id)["challenge"]

    bad = _finish(api, user_id, auth.attest(challenge, origin="http://127.0.0.1:5173"))
    assert _answer(bad) == _refused(422, "verification_failed"), bad.text
    r = _finish(api, user_id, auth.attest(challenge))

    assert _answer(r) == _refused(422, "challenge_expired"), r.text
    assert _listed(api, user_id) == []


def test_finish_after_five_minutes_is_challenge_expired(api, fresh_user, clock):
    user_id = fresh_user()
    auth = SoftAuthenticator()
    challenge = _begin(api, user_id)["challenge"]
    clock.now = T0 + timedelta(minutes=5)

    r = _finish(api, user_id, auth.attest(challenge))

    assert _answer(r) == _refused(422, "challenge_expired"), (
        f"stale challenge was accepted: {r.text}"
    )
    assert _listed(api, user_id) == []


def test_finish_without_begin_is_challenge_expired(api, fresh_user):
    user_id = fresh_user()
    assert _listed(api, user_id) == []
    auth = SoftAuthenticator()

    r = _finish(api, user_id, auth.attest("A" * 43))

    assert _answer(r) == _refused(422, "challenge_expired"), (
        f"finish without begin was not challenge_expired: {r.text}"
    )


def test_finish_without_uv_is_uv_required(api, fresh_user):
    user_id = fresh_user()
    auth = SoftAuthenticator()

    r = _finish(api, user_id, auth.attest(_begin(api, user_id)["challenge"], uv=False))

    assert _answer(r) == _refused(422, "uv_required"), (
        f"registration without UV was not uv_required: {r.text}"
    )
    assert _listed(api, user_id) == []


def test_finish_wrong_origin_is_verification_failed(api, fresh_user):
    user_id = fresh_user()
    auth = SoftAuthenticator()
    challenge = _begin(api, user_id)["challenge"]

    r = _finish(api, user_id, auth.attest(challenge, origin="http://127.0.0.1:5173"))

    assert _answer(r) == _refused(422, "verification_failed"), r.text
    assert _listed(api, user_id) == []


def test_finish_wrong_rp_id_is_verification_failed(api, fresh_user):
    user_id = fresh_user()
    auth = SoftAuthenticator()
    challenge = _begin(api, user_id)["challenge"]

    r = _finish(api, user_id, auth.attest(challenge, rp_id="example.com"))

    assert _answer(r) == _refused(422, "verification_failed"), r.text
    assert _listed(api, user_id) == []


def test_finish_other_challenge_is_verification_failed(api, fresh_user):
    user_id = fresh_user()
    auth = SoftAuthenticator()
    _begin(api, user_id)
    other = secrets.token_bytes(32)

    r = _finish(api, user_id, auth.attest(b64url(other)))

    assert _answer(r) == _refused(422, "verification_failed"), r.text
    assert _listed(api, user_id) == []


def test_finish_duplicate_credential_is_credential_exists(api, fresh_user):
    user_a, user_b = fresh_user(), fresh_user()
    auth = SoftAuthenticator()
    _enrol(api, user_a, auth)

    r = _finish(api, user_b, auth.attest(_begin(api, user_b)["challenge"]))

    assert _answer(r) == _refused(409, "credential_exists"), (
        f"duplicate credential was not credential_exists: {r.text}"
    )
    assert _listed(api, user_b) == []
    assert len(_listed(api, user_a)) == 1


def test_finish_with_empty_transports_stores_null(api, fresh_user):
    user_id = fresh_user()
    auth = SoftAuthenticator()
    r = _finish(api, user_id, auth.attest(_begin(api, user_id)["challenge"], transports=[]))
    assert r.status_code == 201, r.text

    listed = _listed(api, user_id)

    assert [p["transports"] for p in listed] == [None], (
        f"empty transports not stored as null: {listed}"
    )


def test_passkeys_lists_only_callers(api, fresh_user):
    user_a, user_b = fresh_user(), fresh_user()
    auth_a, auth_b = SoftAuthenticator(), SoftAuthenticator()
    _enrol(api, user_a, auth_a)
    _enrol(api, user_b, auth_b)

    listed = _listed(api, user_a)

    assert [p["credential_id"] for p in listed] == [auth_a.credential_id], (
        f"another user's passkey was listed: {listed}"
    )
