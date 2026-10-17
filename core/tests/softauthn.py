"""A software passkey authenticator for the tests: one P-256 credential, attestation "none".

attest() returns a registration response in the browser's JSON shape (contracts §5
`/passkeys/register/finish`); sign() returns a `/sign` body. Every check Core makes can be
broken on purpose through the keyword arguments: the UV and UP flags, the origin, the RP ID
(its hash goes in the authenticator data), the client-data type, the sign count and the
signing key.
"""

import base64
import hashlib
import json
import secrets

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

ORIGIN = "http://localhost:5173"
RP_ID = "localhost"

_UP = 0x01
_UV = 0x04
_AT = 0x40


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _client_data(type_: str, challenge: bytes, origin: str) -> bytes:
    return json.dumps(
        {"type": type_, "challenge": b64url(challenge), "origin": origin, "crossOrigin": False},
        separators=(",", ":"),
    ).encode("utf-8")


def _flags(*, up: bool, uv: bool, at: bool = False) -> int:
    return (_UP if up else 0) | (_UV if uv else 0) | (_AT if at else 0)


class SoftAuthenticator:
    """One credential: a random 16-byte id and a P-256 key."""

    def __init__(self) -> None:
        self.raw_id = secrets.token_bytes(16)
        self.key = ec.generate_private_key(ec.SECP256R1())

    @property
    def credential_id(self) -> str:
        return b64url(self.raw_id)

    def _cose_key(self) -> bytes:
        numbers = self.key.public_key().public_numbers()
        return cbor2.dumps(
            {
                1: 2,  # kty: EC2
                3: -7,  # alg: ES256
                -1: 1,  # crv: P-256
                -2: numbers.x.to_bytes(32, "big"),
                -3: numbers.y.to_bytes(32, "big"),
            }
        )

    def attest(
        self,
        challenge_b64: str,
        *,
        uv: bool = True,
        up: bool = True,
        origin: str = ORIGIN,
        rp_id: str = RP_ID,
        transports: list[str] | None = None,
    ) -> dict:
        """A registration response over `challenge_b64` (base64url, as begin returns it)."""
        if transports is None:
            transports = ["internal", "hybrid"]
        client_data = _client_data("webauthn.create", b64url_decode(challenge_b64), origin)
        auth_data = (
            hashlib.sha256(rp_id.encode()).digest()
            + bytes([_flags(up=up, uv=uv, at=True)])
            + (0).to_bytes(4, "big")
            + bytes(16)  # AAGUID: none
            + len(self.raw_id).to_bytes(2, "big")
            + self.raw_id
            + self._cose_key()
        )
        attestation = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        return {
            "id": self.credential_id,
            "rawId": self.credential_id,
            "type": "public-key",
            "response": {
                "clientDataJSON": b64url(client_data),
                "attestationObject": b64url(attestation),
                "transports": transports,
            },
            "clientExtensionResults": {},
        }

    def sign(
        self,
        challenge: bytes,
        *,
        sign_count: int = 0,
        uv: bool = True,
        up: bool = True,
        origin: str = ORIGIN,
        rp_id: str = RP_ID,
        type_: str = "webauthn.get",
        key: ec.EllipticCurvePrivateKey | None = None,
    ) -> dict:
        """A `/sign` body: an assertion over the raw `challenge` bytes."""
        client_data = _client_data(type_, challenge, origin)
        auth_data = (
            hashlib.sha256(rp_id.encode()).digest()
            + bytes([_flags(up=up, uv=uv)])
            + sign_count.to_bytes(4, "big")
        )
        signed = auth_data + hashlib.sha256(client_data).digest()
        signature = (key or self.key).sign(signed, ec.ECDSA(hashes.SHA256()))
        return {
            "credential_id": self.credential_id,
            "authenticator_data": b64url(auth_data),
            "client_data_json": b64url(client_data),
            "signature": b64url(signature),
        }
