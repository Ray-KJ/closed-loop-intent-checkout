"""Canonical JSON (RFC 8785) and the "sha256:<hex>" hash, per contracts.md Conventions.

Expected hashes were computed outside Python (`printf '<canonical>' | sha256sum`) so these
tests do not check the helper against itself. The contract-shaped vectors double as
reference values for any other component that needs to reproduce a hash.
"""

import hashlib
import json
import re
from datetime import UTC, datetime
from decimal import Decimal

import pytest
import rfc8785

from core.canonical import CanonicalJSONError, canonical_hash, canonical_json

# --- RFC 8785 test data, copied from the RFC text (sections 3.2.2-3.2.4) ---

RFC_SORTING_INPUT = {
    "\u20ac": "Euro Sign",
    "\r": "Carriage Return",
    "\ufb33": "Hebrew Letter Dalet With Dagesh",
    "1": "One",
    "\U0001f600": "Emoji: Grinning Face",
    "\u0080": "Control",
    "\u00f6": "Latin Small Letter O With Diaeresis",
}
RFC_SORTING_ORDER = [
    "Carriage Return",
    "One",
    "Control",
    "Latin Small Letter O With Diaeresis",
    "Euro Sign",
    "Emoji: Grinning Face",
    "Hebrew Letter Dalet With Dagesh",
]

# Section 3.2.4: the canonical bytes of the 3.2.2 sample, in hex.
RFC_SAMPLE_HEX = "".join(
    """
    7b 22 6c 69 74 65 72 61 6c 73 22 3a 5b 6e 75 6c 6c 2c 74 72
    75 65 2c 66 61 6c 73 65 5d 2c 22 6e 75 6d 62 65 72 73 22 3a
    5b 33 33 33 33 33 33 33 33 33 2e 33 33 33 33 33 33 33 2c 31
    65 2b 33 30 2c 34 2e 35 2c 30 2e 30 30 32 2c 31 65 2d 32 37
    5d 2c 22 73 74 72 69 6e 67 22 3a 22 e2 82 ac 24 5c 75 30 30
    30 66 5c 6e 41 27 42 5c 22 5c 5c 5c 5c 5c 22 2f 22 7d
    """.split()
)
# The RFC 3.2.2 "string" input, decoded:
# euro sign, $, U+000F, newline, A, ', B, ", backslash, backslash, ", /
RFC_SAMPLE_STRING = "\u20ac$" + chr(0x0F) + "\nA'B" + '"' + "\\\\" + '"' + "/"


def test_library_matches_rfc_sample_bytes():
    # Pins the dependency to the standard, floats included. Our helper rejects floats
    # (see below), so this is the only place float formatting is exercised.
    sample = {
        "numbers": [333333333.33333329, 1e30, 4.50, 2e-3, 0.000000000000000000000000001],
        "string": RFC_SAMPLE_STRING,
        "literals": [None, True, False],
    }
    assert rfc8785.dumps(sample) == bytes.fromhex(RFC_SAMPLE_HEX)


def test_rfc_string_escaping_and_literals():
    out = canonical_json({"string": RFC_SAMPLE_STRING, "literals": [None, True, False]})
    # Expected bytes are the tail of the RFC's own hex dump, from "string": onwards.
    rfc_string_part = bytes.fromhex(RFC_SAMPLE_HEX).split(b'"string":')[1]
    assert out == b'{"literals":[null,true,false],"string":' + rfc_string_part


def test_rfc_key_order_is_utf16_not_code_point():
    # The emoji (U+1F600) sorts before U+FB33 because its UTF-16 form starts with the
    # surrogate 0xD83D. Python's sorted() / json.dumps(sort_keys=True) would put it last.
    out = json.loads(canonical_json(RFC_SORTING_INPUT))
    assert list(out.values()) == RFC_SORTING_ORDER
    naive = json.dumps(RFC_SORTING_INPUT, sort_keys=True)
    assert list(json.loads(naive).values()) != RFC_SORTING_ORDER


# --- Key order, whitespace, unicode ---


def test_key_order_does_not_change_bytes():
    a = {"size": "M", "max_price": 6000, "nested": {"b": 1, "a": 2}}
    b = {"nested": {"a": 2, "b": 1}, "max_price": 6000, "size": "M"}
    assert (
        canonical_json(a)
        == canonical_json(b)
        == (b'{"max_price":6000,"nested":{"a":2,"b":1},"size":"M"}')
    )


def test_array_order_is_preserved():
    assert canonical_json([3, 1, 2]) == b"[3,1,2]"
    assert canonical_hash([1, 2]) != canonical_hash([2, 1])


def test_non_ascii_is_raw_utf8_not_escaped():
    assert canonical_json({"note": "caf\u00e9"}) == b'{"note":"caf\xc3\xa9"}'
    assert canonical_json("\U0001f600") == b'"\xf0\x9f\x98\x80"'


def test_unicode_is_not_normalized():
    # RFC 8785 does not normalize: precomposed e-acute (U+00E9) and "e" + combining accent
    # (U+0301) look identical but hash differently. Hash what the database holds,
    # never a retyped copy.
    precomposed = canonical_hash({"note": "caf\u00e9"})
    decomposed = canonical_hash({"note": "cafe\u0301"})
    assert precomposed == "sha256:a84c174531ab46d58aaeb9c85aed22981d418f25bead412cd282e97f427a0ba1"
    assert decomposed == "sha256:a959c3552a14d635acca3d4315e9097d11a2ff9d4ab2185dbfe4e66a90b06ed0"


def test_lone_surrogate_is_rejected():
    with pytest.raises(CanonicalJSONError):
        canonical_json({"bad": "\ud83d"})


# --- Hash format and contract-shaped vectors ---


def test_hash_format():
    h = canonical_hash({})
    assert h == "sha256:44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"
    assert h == "sha256:" + hashlib.sha256(b"{}").hexdigest()


def test_cart_vector_from_contracts():
    cart = {
        "intent_id": "int_7f3a",
        "seller_id": "sel_03",
        "items": [
            {
                "slot": "slot1",
                "variant_id": "var_0525500003_M",
                "product_id": "prd_0525500",
                "qty": 1,
                "unit_price": 4999,
            }
        ],
        "total": 4999,
        "currency": "SGD",
    }
    assert canonical_hash(cart) == (
        "sha256:c99a2cc9be87064e560e49e007026819bca8bbb934cf74fa50299138e2ce60b9"
    )


def test_mandate_signed_fields_vector_from_contracts():
    signed = {
        "intent_id": "int_7f3a",
        "user_id": "usr_01",
        "mode": "autonomous",
        "slots": [
            {
                "id": "slot1",
                "hard": {
                    "category": "Trousers",
                    "color": ["Dark Blue"],
                    "size": "M",
                    "max_price": 6000,
                    "qty": 1,
                },
                "soft": [{"id": "s1", "text": "cotton"}, {"id": "s2", "text": "relaxed fit"}],
            }
        ],
        "max_total": None,
        "seller_allowlist": None,
        "expires_at": "2026-10-11T08:00:00Z",
    }
    assert canonical_hash(signed) == (
        "sha256:86b80bd58404f09406dee327dfbb0d639e8f0771fedfe6d5b6b889aad2685e88"
    )


# The section 1 two-slot outfit, signed fields only: the one vector with more than one slot.
OUTFIT_SIGNED = {
    "intent_id": "int_8b21",
    "user_id": "usr_01",
    "mode": "confirm",
    "slots": [
        {
            "id": "slot1",
            "hard": {
                "category": "Trousers",
                "color": ["Dark Blue"],
                "size": "M",
                "max_price": None,
                "qty": 1,
            },
            "soft": [{"id": "s1", "text": "relaxed fit"}],
        },
        {
            "id": "slot2",
            "hard": {
                "category": "T-shirt",
                "color": ["Black"],
                "size": "M",
                "max_price": None,
                "qty": 1,
            },
            "soft": [{"id": "s1", "text": "cotton"}],
        },
    ],
    "max_total": 10000,
    "seller_allowlist": ["sel_03", "sel_07"],
    "expires_at": "2026-10-11T09:00:00Z",
}


def test_outfit_signed_fields_vector_from_contracts():
    assert canonical_hash(OUTFIT_SIGNED) == (
        "sha256:3b3fff0f0dff920404bd8d4e740f54d01af26878ecb2e38772bf72f6623c9ac7"
    )


def test_outfit_slot_order_changes_the_hash():
    # `slots` is a sequence (contracts Conventions): the same slots in another order are a
    # different mandate, so a component that reorders arrays fails this vector.
    reversed_slots = {**OUTFIT_SIGNED, "slots": OUTFIT_SIGNED["slots"][::-1]}
    assert canonical_hash(reversed_slots) == (
        "sha256:0cc03c0f0e72b07025cba3fe8b077550842cfeecfca21e00b6c3b5fcea99d17b"
    )


# --- What the helper refuses ---


@pytest.mark.parametrize(
    "value, path",
    [
        (49.99, "$"),
        ({"total": 4999.0}, "$.total"),
        ({"items": [{"unit_price": 49.99}]}, "$.items[0].unit_price"),
    ],
)
def test_floats_are_rejected_with_path(value, path):
    # Money is integer cents; a float in a hashed payload means a contract was broken
    # upstream. Fail here, with the location, rather than as a hash mismatch later.
    with pytest.raises(CanonicalJSONError, match=rf"float .* at {re.escape(path)}"):
        canonical_json(value)


def test_bools_are_not_mistaken_for_numbers():
    assert canonical_json({"ok": True, "n": 0}) == b'{"n":0,"ok":true}'


def test_integers_beyond_2_pow_53_are_rejected():
    # JSON numbers are IEEE doubles in other languages; past 2**53 they silently round.
    assert canonical_json(2**53 - 1) == b"9007199254740991"
    with pytest.raises(CanonicalJSONError):
        canonical_json(2**53)


@pytest.mark.parametrize(
    "value",
    [
        {"at": datetime(2026, 10, 10, 8, tzinfo=UTC)},  # times must already be ISO strings
        {"amount": Decimal("49.99")},
        {1: "non-string key"},
        {"s": {1, 2}},
    ],
)
def test_unsupported_types_are_rejected(value):
    with pytest.raises(CanonicalJSONError):
        canonical_json(value)
