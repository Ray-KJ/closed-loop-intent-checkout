"""The one canonical-JSON helper (RFC 8785 / JCS) and the "sha256:<hex>" hash built on it.

Everything that hashes or builds a passkey challenge goes through here; never serialize
by hand (json.dumps(sort_keys=True) sorts keys by code point, RFC 8785 by UTF-16).

Stricter than RFC 8785 on purpose: floats are rejected. Hashed payloads carry money as
integer cents, so a float means a contract was broken upstream, and failing here with the
location beats a hash mismatch at checkout.
"""

import hashlib
from collections.abc import Mapping

import rfc8785


class CanonicalJSONError(ValueError):
    """The value cannot be canonicalized: a float, an unsupported type, an integer outside
    +/-(2**53 - 1), a non-string key, or a string that is not valid UTF-8."""


def canonical_json(value: object) -> bytes:
    """Return the RFC 8785 canonical UTF-8 bytes of a JSON-shaped value."""
    _reject_floats(value, "$")
    try:
        return rfc8785.dumps(value)
    except rfc8785.CanonicalizationError as e:
        raise CanonicalJSONError(str(e)) from e


def canonical_hash(value: object) -> str:
    """Return "sha256:<hex>" over the canonical JSON of value."""
    return "sha256:" + hashlib.sha256(canonical_json(value)).hexdigest()


def _reject_floats(value: object, path: str) -> None:
    if isinstance(value, float):
        raise CanonicalJSONError(
            f"float {value!r} at {path}; numbers in hashed payloads must be integers "
            "(money is integer cents)"
        )
    if isinstance(value, Mapping):
        for key, item in value.items():
            _reject_floats(item, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for i, item in enumerate(value):
            _reject_floats(item, f"{path}[{i}]")
