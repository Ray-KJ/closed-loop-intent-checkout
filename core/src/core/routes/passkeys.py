"""Passkey enrolment: POST /passkeys/register/begin and /finish, and GET /passkeys (D27).

Thin wrappers over core.passkeys; the user is the caller (`X-Demo-User`), never a body
field. A PasskeyRejected becomes Core's refusal with its own status and reason.
"""

from datetime import datetime
from typing import Annotated, Any, NotRequired, TypedDict

from fastapi import APIRouter, Body, Depends
from psycopg import Connection

from core import passkeys
from core.db import get_conn
from core.users import caller, now, refusal

router = APIRouter()

Caller = Annotated[str, Depends(caller)]
Conn = Annotated[Connection, Depends(get_conn)]
Now = Annotated[datetime, Depends(now)]


class CredentialDescriptor(TypedDict):
    type: str
    id: str
    transports: NotRequired[list[str]]


class RelyingParty(TypedDict):
    id: str
    name: str


class UserEntity(TypedDict):
    id: str
    name: str
    displayName: str


class CredentialParam(TypedDict):
    type: str
    alg: int


class AuthenticatorSelection(TypedDict):
    userVerification: str


class CreationOptions(TypedDict):
    rp: RelyingParty
    user: UserEntity
    challenge: str
    pubKeyCredParams: list[CredentialParam]
    excludeCredentials: list[CredentialDescriptor]
    authenticatorSelection: AuthenticatorSelection
    attestation: str
    timeout: int


class Enrolled(TypedDict):
    credential_id: str
    created_at: str


class Passkey(TypedDict):
    credential_id: str
    transports: list[str] | None
    created_at: str


@router.post("/passkeys/register/begin", response_model=CreationOptions)
def register_begin(user_id: Caller, conn: Conn, moment: Now) -> dict:
    try:
        return passkeys.begin_registration(conn, user_id, now=moment)
    except passkeys.PasskeyRejected as e:
        raise refusal(e.status, e.reason) from e


@router.post("/passkeys/register/finish", status_code=201, response_model=Enrolled)
def register_finish(
    response: Annotated[dict[str, Any], Body()], user_id: Caller, conn: Conn, moment: Now
) -> dict:
    try:
        return passkeys.finish_registration(conn, user_id, response, now=moment)
    except passkeys.PasskeyRejected as e:
        raise refusal(e.status, e.reason) from e


@router.get("/passkeys", response_model=list[Passkey])
def list_passkeys(user_id: Caller, conn: Conn) -> list[dict]:
    return passkeys.list_passkeys(conn, user_id)
