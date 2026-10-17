"""Passkeys: enrol one per user, list them, and verify an assertion (D27, contracts §5, §8).

Registration is two calls. begin_registration stores a random 32-byte challenge for the
user (single use, valid CHALLENGE_TTL) and returns the WebAuthn creation options, built by
hand so they carry exactly the contract's keys. finish_registration uses that challenge up,
whether the response then passes or not, and verifies the response with py_webauthn
(attestation "none"). A user enrols one passkey (`already_enrolled`): begin refuses an
enrolled user, and the database's unique index on `user_id` refuses a second passkey at
finish, however two enrolments overlap.

verify_assertion runs inside the caller's transaction (/sign today, /approve-cart later):
it locks the credential row, so the sign-count comparison and update cannot interleave with
another assertion using the same credential. py_webauthn is called with a stored count of 0
and user verification off, so its own count and UV checks never fire first; Core checks
both itself and names the reasons `uv_required` and `sign_count_regressed`.

Lines marked `# rule:` are each guarded by a deletion test.
"""

import secrets
from datetime import UTC, datetime, timedelta

import webauthn
from psycopg import Connection
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url, parse_authenticator_data
from webauthn.helpers.exceptions import WebAuthnException

from core import settings
from core.db import require_transaction

CHALLENGE_TTL = timedelta(minutes=5)
# How long the browser may wait for the user, in ms: the challenge's lifetime.
TIMEOUT_MS = 300_000
# The unique index that holds a user to one passkey (migration 0005).
_USER_ID_INDEX = "passkey_credentials_user_id_idx"

# Anything parsing or verifying a response can raise for a malformed or failing one.
_VERIFY_ERRORS = (WebAuthnException, KeyError, TypeError, ValueError)

_HAS_PASSKEY = "SELECT 1 FROM passkey_credentials WHERE user_id = %s LIMIT 1"
_USER_NAME = "SELECT name FROM users WHERE user_id = %s"
_UPSERT_CHALLENGE = (
    "INSERT INTO passkey_challenges (user_id, challenge, created_at) VALUES (%s, %s, %s)"
    " ON CONFLICT (user_id) DO UPDATE"
    " SET challenge = EXCLUDED.challenge, created_at = EXCLUDED.created_at"
)
_TAKE_CHALLENGE = (
    "SELECT challenge, created_at FROM passkey_challenges WHERE user_id = %s FOR UPDATE"
)
_DELETE_CHALLENGE = "DELETE FROM passkey_challenges WHERE user_id = %s"
_FIND_CREDENTIAL_ID = "SELECT 1 FROM passkey_credentials WHERE credential_id = %s"
_INSERT_CREDENTIAL = (
    "INSERT INTO passkey_credentials"
    " (credential_id, user_id, public_key, sign_count, transports, created_at)"
    " VALUES (%s, %s, %s, %s, %s, %s)"
)
_LIST_PASSKEYS = (
    "SELECT credential_id, transports, created_at FROM passkey_credentials"
    " WHERE user_id = %(user_id)s"  # rule: passkeys_own_only
    " ORDER BY created_at, credential_id"
)
_LOCK_CREDENTIAL = (
    "SELECT user_id, public_key, sign_count FROM passkey_credentials"
    " WHERE credential_id = %s FOR UPDATE"
)
_STORE_SIGN_COUNT = "UPDATE passkey_credentials SET sign_count = %s WHERE credential_id = %s"


class PasskeyRejected(Exception):
    """A passkey request Core refuses: `reason` and the HTTP `status` it answers with.
    Deliberately not a ValueError, so a programming error is never caught as a refusal."""

    def __init__(self, reason: str, status: int) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status


def _already_enrolled() -> PasskeyRejected:
    return PasskeyRejected("already_enrolled", 409)


def _challenge_expired() -> PasskeyRejected:
    return PasskeyRejected("challenge_expired", 422)


def _verification_failed() -> PasskeyRejected:
    return PasskeyRejected("verification_failed", 422)


def _uv_required() -> PasskeyRejected:
    return PasskeyRejected("uv_required", 422)


def begin_registration(conn: Connection, user_id: str, *, now: datetime) -> dict:
    """Store a fresh challenge for the user (replacing any earlier one) and return the
    creation options. Raises PasskeyRejected(already_enrolled) if the user has a passkey."""
    with conn.transaction():
        enrolled = conn.execute(_HAS_PASSKEY, [user_id]).fetchone()
        if enrolled is not None:  # rule: already_enrolled
            raise _already_enrolled()
        challenge = secrets.token_bytes(32)
        conn.execute(_UPSERT_CHALLENGE, [user_id, challenge, now])
        name = conn.execute(_USER_NAME, [user_id]).fetchone()[0]
    return {
        "rp": {"id": settings.webauthn_rp_id(), "name": settings.webauthn_rp_name()},
        "user": {
            "id": bytes_to_base64url(user_id.encode("utf-8")),
            "name": user_id,
            "displayName": name,
        },
        "challenge": bytes_to_base64url(challenge),
        "pubKeyCredParams": [
            {"type": "public-key", "alg": -7},
            {"type": "public-key", "alg": -257},
        ],
        "excludeCredentials": [],
        "authenticatorSelection": {"userVerification": "required"},
        "attestation": "none",
        "timeout": TIMEOUT_MS,
    }


def finish_registration(conn: Connection, user_id: str, response: dict, *, now: datetime) -> dict:
    """Verify the browser's registration response against the user's stored challenge and
    store the credential; return `{credential_id, created_at}`.

    Every call that finds a challenge uses it up, refused or not: the challenge is taken in
    its own transaction, committed before any refusal below is raised. Raises
    PasskeyRejected: `challenge_expired` (none stored, or older than CHALLENGE_TTL),
    `verification_failed`, `uv_required`, `credential_exists`, `already_enrolled` (the user
    gained a passkey after their begin).
    """
    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        challenge = cur.execute(_TAKE_CHALLENGE, [user_id]).fetchone()
        if challenge is None:  # rule: challenge_present
            raise _challenge_expired()
        conn.execute(_DELETE_CHALLENGE, [user_id])  # rule: challenge_single_use
    if now >= challenge["created_at"] + CHALLENGE_TTL:  # rule: challenge_ttl
        raise _challenge_expired()
    try:
        verified = webauthn.verify_registration_response(
            credential=response,
            expected_challenge=bytes(challenge["challenge"]),
            expected_origin=settings.webauthn_origins(),
            expected_rp_id=settings.webauthn_rp_id(),
            require_user_verification=False,
        )
    except _VERIFY_ERRORS as e:
        raise _verification_failed() from e
    if not verified.user_verified:  # rule: register_uv_required
        raise _uv_required()
    credential_id = bytes_to_base64url(verified.credential_id)
    with conn.transaction():
        existing = conn.execute(_FIND_CREDENTIAL_ID, [credential_id]).fetchone()
        if existing is not None:  # rule: credential_exists
            raise PasskeyRejected("credential_exists", 409)
        transports = _transports(response)
        transports = transports or None  # rule: transports_empty_is_null
        try:
            conn.execute(
                _INSERT_CREDENTIAL,
                [
                    credential_id,
                    user_id,
                    verified.credential_public_key,
                    verified.sign_count,
                    Jsonb(transports) if transports is not None else None,
                    now,
                ],
            )
        except UniqueViolation as e:
            if e.diag.constraint_name == _USER_ID_INDEX:  # rule: unique_user_is_already_enrolled
                raise _already_enrolled() from e
            raise
    return {"credential_id": credential_id, "created_at": _format_time(now)}


def list_passkeys(conn: Connection, user_id: str) -> list[dict]:
    """The user's passkeys: `[{credential_id, transports, created_at}]`, oldest first."""
    rows = conn.cursor(row_factory=dict_row).execute(_LIST_PASSKEYS, {"user_id": user_id})
    return [
        {
            "credential_id": row["credential_id"],
            "transports": row["transports"],
            "created_at": _format_time(row["created_at"]),
        }
        for row in rows
    ]


def request_options(conn: Connection, user_id: str, challenge: bytes) -> dict:
    """The WebAuthn request options over `challenge` for the user's passkeys; a passkey with
    no transports appears without the key (contracts §5 "Request options")."""
    allow = []
    for passkey in list_passkeys(conn, user_id):
        entry = {
            "type": "public-key",
            "id": passkey["credential_id"],
            "transports": passkey["transports"],
        }
        if not entry["transports"]:  # rule: omit_null_transports
            del entry["transports"]
        allow.append(entry)
    return {
        "challenge": bytes_to_base64url(challenge),
        "rpId": settings.webauthn_rp_id(),
        "allowCredentials": allow,
        "userVerification": "required",
        "timeout": TIMEOUT_MS,
    }


def verify_assertion(conn: Connection, *, user_id: str, assertion: dict, challenge: bytes) -> None:
    """Check a passkey assertion over `challenge` for `user_id` and store the new sign count.

    `assertion` holds the four base64url strings of the /sign body. Must run inside the
    caller's transaction: the credential row stays locked until it commits. Raises
    PasskeyRejected: `verification_failed`, `wrong_user`, `uv_required`,
    `sign_count_regressed` (contracts §8 "Verification").
    """
    require_transaction(conn)
    try:
        raw_id = base64url_to_bytes(assertion["credential_id"])
        authenticator_data = base64url_to_bytes(assertion["authenticator_data"])
        client_data_json = base64url_to_bytes(assertion["client_data_json"])
        signature = base64url_to_bytes(assertion["signature"])
    except (KeyError, TypeError, ValueError) as e:
        raise _verification_failed() from e
    credential_id = bytes_to_base64url(raw_id)
    cur = conn.cursor(row_factory=dict_row)
    credential = cur.execute(_LOCK_CREDENTIAL, [credential_id]).fetchone()
    if credential is None:  # rule: credential_known
        raise _verification_failed()
    if credential["user_id"] != user_id:  # rule: wrong_user
        raise PasskeyRejected("wrong_user", 422)
    try:
        verified = webauthn.verify_authentication_response(
            credential={
                "id": credential_id,
                "rawId": credential_id,
                "type": "public-key",
                "response": {
                    "authenticatorData": bytes_to_base64url(authenticator_data),
                    "clientDataJSON": bytes_to_base64url(client_data_json),
                    "signature": bytes_to_base64url(signature),
                },
            },
            expected_challenge=challenge,
            expected_rp_id=settings.webauthn_rp_id(),
            expected_origin=settings.webauthn_origins(),
            credential_public_key=bytes(credential["public_key"]),
            credential_current_sign_count=0,
            require_user_verification=False,
        )
        flags = parse_authenticator_data(authenticator_data).flags
    except _VERIFY_ERRORS as e:
        raise _verification_failed() from e
    if not flags.uv:  # rule: sign_uv_required
        raise _uv_required()
    stored = credential["sign_count"]
    received = verified.new_sign_count
    if not _count_ok(stored, received):  # rule: sign_count_regressed
        raise PasskeyRejected("sign_count_regressed", 422)
    conn.execute(_STORE_SIGN_COUNT, [received, credential_id])  # rule: store_sign_count


def _count_ok(stored: int, received: int) -> bool:
    """Both 0 is accepted (synced passkeys always report 0); otherwise the count must rise."""
    if stored == 0 and received == 0:  # rule: sign_count_both_zero
        return True
    return received > stored


def _transports(response: dict) -> list[str] | None:
    """`response.transports` as sent, its string entries only; `None` if absent or not a list."""
    inner = response.get("response")
    raw = inner.get("transports") if isinstance(inner, dict) else None
    if not isinstance(raw, list):
        return None
    return [t for t in raw if isinstance(t, str)]


def _format_time(moment: datetime) -> str:
    """The signed time format (contracts Conventions), as mandates._format_time."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
