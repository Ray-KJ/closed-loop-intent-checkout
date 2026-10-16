"""Mandates: create, edit, register and pick checks (D13, D16, D25, D26, D28, D29, D31, D37,
contracts §1, §4, §5).

The pick tests are pure and run with Postgres stopped. Database tests use autocommit
connections (CONNECT_KWARGS), as the routes will. Every database test either uses a fresh
random id with a fresh `raw_request` marker and first asserts exactly one row carries it,
or (the pinned vectors) first asserts its fixed id is absent, so no test can pass on
leftovers. Rejections are caught with try/except and asserted with a plain `assert`, so
the failure message is a fixed string a deletion test can name.
"""

import secrets
from datetime import UTC, datetime
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from pydantic import ValidationError

from core import lifecycle
from core.db import CONNECT_KWARGS
from core.lifecycle import TransitionRejected
from core.mandates import (
    MandateNotFound,
    MandateRejected,
    PickItem,
    Reason,
    Slot,
    check_pick,
    create_mandate,
    edit_draft,
    register_mandate,
)


@pytest.fixture
def connect(test_database_url):
    """Opens autocommit connections to the test database; closes them all at teardown."""
    opened = []

    def _connect() -> psycopg.Connection:
        conn = psycopg.connect(test_database_url, **CONNECT_KWARGS)
        opened.append(conn)
        return conn

    yield _connect
    for conn in opened:
        conn.close()


@pytest.fixture
def conn(connect):
    return connect()


def _marker() -> str:
    return f"marker {uuid4().hex}"


def _user() -> str:
    return "usr_" + secrets.token_hex(8)


def _at(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _rows(conn, marker: str) -> int:
    query = "SELECT count(*) FROM mandates WHERE raw_request = %s"
    return conn.execute(query, [marker]).fetchone()[0]


def _rows_with(conn, intent_id: str, marker: str) -> int:
    query = "SELECT count(*) FROM mandates WHERE intent_id = %s AND raw_request = %s"
    return conn.execute(query, [intent_id, marker]).fetchone()[0]


def _column(conn, intent_id: str, column: str):
    query = sql.SQL("SELECT {} FROM mandates WHERE intent_id = %s").format(sql.Identifier(column))
    return conn.execute(query, [intent_id]).fetchone()[0]


def _hard(qty: int = 1, color=None, max_price=None) -> dict:
    return {"category": None, "color": color, "size": None, "max_price": max_price, "qty": qty}


def _slot(slot_id: str, **hard) -> dict:
    return {"id": slot_id, "hard": _hard(**hard), "soft": []}


def _create(conn, slots, marker: str, **fields) -> str:
    args = {
        "user_id": "usr_01",
        "raw_request": marker,
        "mode": "autonomous",
        "slots": slots,
        "max_total": 10000,
        "seller_allowlist": None,
        **fields,
    }
    return create_mandate(conn, **args)


# --- check_pick (pure) ---

SLOTS = [
    Slot.model_validate(_slot("slot1", qty=1)),
    Slot.model_validate(_slot("slot2", qty=2)),
    Slot.model_validate(_slot("slot3", qty=1)),
]
SELLERS = {
    "var_a03": "sel_03",
    "var_b03": "sel_03",
    "var_c03": "sel_03",
    "var_07": "sel_07",
    "var_11": "sel_11",
}
VALID = [
    PickItem(slot="slot1", variant_id="var_a03", qty=1),
    PickItem(slot="slot2", variant_id="var_b03", qty=2),
    PickItem(slot="slot3", variant_id="var_c03", qty=1),
]


def _item(slot: str, variant_id: str, qty: int) -> PickItem:
    return PickItem(slot=slot, variant_id=variant_id, qty=qty)


def _baseline() -> None:
    assert check_pick(SLOTS, VALID, SELLERS) == [], "baseline pick is not valid"


def test_pick_unknown_variant_fails_alone():
    _baseline()
    pick = [VALID[0], _item("slot2", "var_missing", 2), VALID[2]]
    expected = [{"code": "unknown_variant", "item": 1}]
    assert check_pick(SLOTS, pick, SELLERS) == expected, "unknown_variant not reported"


def test_pick_unknown_slot_fails_alone():
    _baseline()
    pick = [*VALID, _item("slot4", "var_a03", 1)]
    expected = [{"code": "unknown_slot", "item": 3}]
    assert check_pick(SLOTS, pick, SELLERS) == expected, "unknown_slot not reported"


def test_pick_duplicate_slot_fails_alone():
    _baseline()
    pick = [*VALID, _item("slot2", "var_b03", 2)]
    expected = [{"code": "duplicate_slot", "slot": "slot2"}]
    assert check_pick(SLOTS, pick, SELLERS) == expected, "duplicate_slot not reported"


def test_pick_unfilled_slot_fails_alone():
    _baseline()
    pick = [VALID[0], VALID[2]]
    expected = [{"code": "unfilled_slot", "slot": "slot2"}]
    assert check_pick(SLOTS, pick, SELLERS) == expected, "unfilled_slot not reported"


def test_pick_qty_mismatch_fails_alone():
    _baseline()
    pick = [VALID[0], _item("slot2", "var_b03", 1), VALID[2]]
    expected = [{"code": "qty_mismatch", "item": 1}]
    assert check_pick(SLOTS, pick, SELLERS) == expected, "qty_mismatch not reported"


def test_pick_mixed_sellers_fails_alone():
    _baseline()
    # Reverse-sorted sellers in pick order, so a missing sort shows.
    pick = [_item("slot1", "var_11", 1), _item("slot2", "var_07", 2), _item("slot3", "var_a03", 1)]
    expected = [{"code": "mixed_sellers", "sellers": ["sel_03", "sel_07", "sel_11"]}]
    assert check_pick(SLOTS, pick, SELLERS) == expected, "mixed_sellers not reported"


def test_pick_reports_every_reason_in_fixed_order():
    _baseline()
    pick = [
        _item("slot1", "var_missing", 1),
        _item("slot9", "var_a03", 1),
        _item("slot1", "var_b03", 3),
        _item("slot8", "var_missing", 1),
        _item("slot3", "var_07", 2),
        _item("slot3", "var_11", 1),
    ]
    expected = [
        {"code": "unknown_variant", "item": 0},
        {"code": "unknown_variant", "item": 3},
        {"code": "unknown_slot", "item": 1},
        {"code": "unknown_slot", "item": 3},
        {"code": "duplicate_slot", "slot": "slot1"},
        {"code": "duplicate_slot", "slot": "slot3"},
        {"code": "unfilled_slot", "slot": "slot2"},
        {"code": "qty_mismatch", "item": 2},
        {"code": "qty_mismatch", "item": 4},
        {"code": "mixed_sellers", "sellers": ["sel_03", "sel_07", "sel_11"]},
    ]
    assert check_pick(SLOTS, pick, SELLERS) == expected, "reasons not all reported in fixed order"


# --- register: spending ceiling and expiry ---


def test_unbounded_mandate_rejected_at_register(conn):
    marker = _marker()
    # One slot bounded and one not, so an "any slot has a max_price" check fails.
    slots = [_slot("slot1", max_price=6000), _slot("slot2", max_price=None)]
    intent_id = _create(conn, slots, marker, max_total=None)
    assert _rows_with(conn, intent_id, marker) == 1
    assert _column(conn, intent_id, "status") == "DRAFT"

    error = None
    try:
        register_mandate(conn, intent_id, user_id="usr_01")
    except MandateRejected as e:
        error = e
    assert error is not None, "unbounded mandate was registered"
    assert error.reasons == [Reason.UNBOUNDED]
    assert _column(conn, intent_id, "status") == "DRAFT"


def test_expired_draft_is_persisted_as_expired_at_register(conn):
    marker = _marker()
    intent_id = _create(conn, [_slot("slot1")], marker)
    assert _rows_with(conn, intent_id, marker) == 1
    assert _column(conn, intent_id, "status") == "DRAFT"
    deadline = _at(_column(conn, intent_id, "expires_at"))

    error = None
    try:
        # The exact instant counts as expired (contracts §4, C9).
        register_mandate(conn, intent_id, user_id="usr_01", now=deadline)
    except TransitionRejected as e:
        error = e
    assert error is not None, "expired mandate was registered"
    assert error.reason == lifecycle.Reason.EXPIRED
    assert _column(conn, intent_id, "status") == "EXPIRED", "EXPIRED move was not persisted"
    logged = conn.execute(
        "SELECT from_status, actor FROM mandate_log WHERE intent_id = %s AND to_status = 'EXPIRED'",
        [intent_id],
    ).fetchall()
    assert logged == [("DRAFT", "platform_ops")]


# --- sets sorted and deduped on write ---


def test_color_sorted_and_deduped_on_write(conn):
    marker = _marker()
    slots = [
        _slot("slot1", color=["Dark Blue", "Black", "Dark Blue"]),
        _slot("slot2", color=["White", "Black", "White"]),
    ]
    intent_id = _create(conn, slots, marker)
    assert _rows_with(conn, intent_id, marker) == 1

    colors = [slot["hard"]["color"] for slot in _column(conn, intent_id, "slots")]
    assert colors == [["Black", "Dark Blue"], ["Black", "White"]], (
        "hard.color is not stored as a sorted set"
    )


def test_seller_allowlist_sorted_and_deduped_on_write(conn):
    marker = _marker()
    allowlist = ["sel_07", "sel_03", "sel_07"]
    intent_id = _create(conn, [_slot("slot1")], marker, seller_allowlist=allowlist)
    assert _rows_with(conn, intent_id, marker) == 1

    assert _column(conn, intent_id, "seller_allowlist") == ["sel_03", "sel_07"], (
        "seller_allowlist is not stored as a sorted set"
    )


# --- the pinned contract vectors (contracts Conventions "Reference hashes") ---

JOGGERS_SLOTS = [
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
]
OUTFIT_SLOTS = [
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
]


def _absent(conn, intent_id: str) -> bool:
    query = "SELECT count(*) FROM mandates WHERE intent_id = %s"
    return conn.execute(query, [intent_id]).fetchone()[0] == 0


def _log_count(conn, intent_id: str) -> int:
    query = "SELECT count(*) FROM mandate_log WHERE intent_id = %s"
    return conn.execute(query, [intent_id]).fetchone()[0]


def _log_reasons(conn, intent_id: str) -> list[str]:
    query = "SELECT reason FROM mandate_log WHERE intent_id = %s ORDER BY log_id"
    return [row[0] for row in conn.execute(query, [intent_id]).fetchall()]


def test_joggers_challenge_matches_pinned_vector(conn):
    assert _absent(conn, "int_7f3a")
    create_mandate(
        conn,
        user_id="usr_01",
        raw_request="navy cotton joggers, size M, under $60, relaxed fit",
        mode="autonomous",
        slots=JOGGERS_SLOTS,
        max_total=None,
        seller_allowlist=None,
        intent_id="int_7f3a",
        now=_at("2026-10-10T08:00:00Z"),
    )
    expires_at = _column(conn, "int_7f3a", "expires_at")
    assert expires_at == "2026-10-11T08:00:00Z", "expires_at is not created_at + 24 h"

    challenge = register_mandate(
        conn, "int_7f3a", user_id="usr_01", now=_at("2026-10-10T08:00:01Z")
    )

    assert len(challenge) == 32, "challenge is not a raw 32-byte digest"
    assert challenge == bytes.fromhex(
        "86b80bd58404f09406dee327dfbb0d639e8f0771fedfe6d5b6b889aad2685e88"
    ), "challenge does not match the pinned joggers vector"


def test_outfit_challenge_matches_pinned_vector(conn):
    assert _absent(conn, "int_8b21")
    create_mandate(
        conn,
        user_id="usr_01",
        raw_request=(
            "navy joggers and a black tee, size M, about $100 in total,"
            " relaxed-fit joggers, cotton tee"
        ),
        mode="confirm",
        slots=OUTFIT_SLOTS,
        max_total=10000,
        seller_allowlist=["sel_03", "sel_07"],
        intent_id="int_8b21",
        now=_at("2026-10-10T09:00:00Z"),
    )
    expires_at = _column(conn, "int_8b21", "expires_at")
    assert expires_at == "2026-10-11T09:00:00Z", "expires_at is not created_at + 24 h"

    challenge = register_mandate(
        conn, "int_8b21", user_id="usr_01", now=_at("2026-10-10T09:00:01Z")
    )

    assert len(challenge) == 32, "challenge is not a raw 32-byte digest"
    assert challenge == bytes.fromhex(
        "3b3fff0f0dff920404bd8d4e740f54d01af26878ecb2e38772bf72f6623c9ac7"
    ), "challenge does not match the pinned outfit vector"


# --- structural limits (rejected by create_mandate before any write) ---


def _base_slots() -> list[dict]:
    """A valid two-slot base; soft id s1 appears in both slots, which is allowed."""
    return [
        {
            "id": "slot1",
            "hard": _hard(qty=1, color=None),
            "soft": [{"id": "s1", "text": "cotton"}, {"id": "s2", "text": "relaxed fit"}],
        },
        {
            "id": "slot2",
            "hard": _hard(qty=1, color=["Black"]),
            "soft": [{"id": "s1", "text": "cotton"}],
        },
    ]


def _assert_rejected(conn, slots: list[dict], case: str, phrase: str, **fields) -> None:
    base = _marker()
    _create(conn, _base_slots(), base)
    assert _rows(conn, base) == 1

    changed = _marker()
    error = None
    try:
        _create(conn, slots, changed, **fields)
    except ValidationError as e:
        error = e
    assert error is not None, f"{case} was accepted"
    assert phrase in str(error)
    assert _rows(conn, changed) == 0


def test_empty_slot_list_rejected(conn):
    _assert_rejected(conn, [], "empty slot list", "at least 1 slot")


def test_fourth_slot_rejected(conn):
    slots = _base_slots()
    for slot_id in ("slot3", "slot4"):
        slots.append({**_base_slots()[1], "id": slot_id})
    _assert_rejected(conn, slots, "fourth slot", "at most 3 slots")


def test_duplicate_slot_id_rejected(conn):
    slots = _base_slots()
    slots[1]["id"] = "slot1"
    _assert_rejected(conn, slots, "duplicate slot id", "duplicate slot id")


def test_qty_below_one_rejected(conn):
    slots = _base_slots()
    slots[1]["hard"]["qty"] = 0
    _assert_rejected(conn, slots, "qty 0", "qty must be at least 1")


def test_empty_color_list_rejected(conn):
    slots = _base_slots()
    slots[1]["hard"]["color"] = []
    _assert_rejected(conn, slots, "empty color list", "color must not be empty")


def test_duplicate_soft_id_rejected(conn):
    slots = _base_slots()
    slots[0]["soft"][1]["id"] = "s1"
    _assert_rejected(conn, slots, "duplicate soft id", "duplicate soft id")


# --- register error paths (nothing written) ---


def test_register_unknown_intent_raises_not_found(conn):
    intent_id = "int_" + secrets.token_hex(8)
    assert _absent(conn, intent_id) and _log_count(conn, intent_id) == 0, (
        "fresh intent_id already exists"
    )

    error = None
    try:
        register_mandate(conn, intent_id, user_id=_user())
    except MandateNotFound as e:
        error = e
    assert error is not None, "unknown intent_id did not raise MandateNotFound"
    assert _absent(conn, intent_id) and _log_count(conn, intent_id) == 0, (
        "register wrote a row for an unknown intent_id"
    )


def test_second_register_rejected_without_writes(conn):
    marker = _marker()
    intent_id = _create(conn, [_slot("slot1")], marker)
    assert _rows_with(conn, intent_id, marker) == 1
    assert _column(conn, intent_id, "status") == "DRAFT"
    register_mandate(conn, intent_id, user_id="usr_01")

    error = None
    try:
        # REGISTERED -> REGISTERED is not a §4 move; the default clock is 24 h from expiry.
        register_mandate(conn, intent_id, user_id="usr_01")
    except TransitionRejected as e:
        error = e
    assert error is not None, "second register was not rejected"
    # An expiry rejection carries a move, so it can't pass here.
    assert error.reason == lifecycle.Reason.NOT_ALLOWED and error.move is None, (
        "second register rejected for the wrong reason"
    )
    assert _column(conn, intent_id, "status") == "REGISTERED", (
        "status changed on a rejected register"
    )
    assert _log_reasons(conn, intent_id) == ["created", "registered"], (
        "rejected register wrote a log row"
    )


def test_register_with_naive_now_raises_type_error(conn):
    marker = _marker()
    intent_id = _create(conn, [_slot("slot1")], marker)
    assert _rows_with(conn, intent_id, marker) == 1
    assert _column(conn, intent_id, "status") == "DRAFT"

    error = None
    try:
        register_mandate(conn, intent_id, user_id="usr_01", now=datetime(2026, 10, 10, 8, 0, 1))
    except TypeError as e:
        error = e
    assert error is not None, "naive now was accepted"
    assert _column(conn, intent_id, "status") == "DRAFT", "status changed on a naive now"
    assert _log_reasons(conn, intent_id) == ["created"], "naive now wrote a log row"


# --- revision 3: size set and empty allowlist (rejected by create_mandate) ---


def test_unknown_size_rejected(conn):
    slots = _base_slots()
    # Lower case, so a case-folding check fails too (D29).
    slots[1]["hard"]["size"] = "m"
    _assert_rejected(conn, slots, "unknown size", "size must be one of XS, S, M, L, XL")


def test_empty_seller_allowlist_rejected(conn):
    _assert_rejected(
        conn,
        _base_slots(),
        "empty seller_allowlist",
        "seller_allowlist must not be empty",
        seller_allowlist=[],
    )


# --- revision 3: register reports every reason and answers only its own user ---

T = _at("2026-10-10T08:00:00Z")


def test_register_expiry_too_soon_rejected(conn):
    marker = _marker()
    intent_id = _create(conn, [_slot("slot1")], marker, now=T)
    assert _rows_with(conn, intent_id, marker) == 1
    assert _column(conn, intent_id, "status") == "DRAFT"
    assert _column(conn, intent_id, "expires_at") == "2026-10-11T08:00:00Z"

    error = None
    try:
        # 59 min 59 s before expiry: one second inside the minimum.
        register_mandate(conn, intent_id, user_id="usr_01", now=_at("2026-10-11T07:00:01Z"))
    except MandateRejected as e:
        error = e
    assert error is not None, "expires_too_soon mandate was registered"
    assert error.reasons == [Reason.EXPIRES_TOO_SOON], "register rejected for the wrong reason"
    assert _column(conn, intent_id, "status") == "DRAFT" and _log_reasons(conn, intent_id) == [
        "created"
    ], "rejected register wrote a change"


def test_register_reports_every_reason_in_fixed_order(conn):
    marker = _marker()
    slots = [_slot("slot1", max_price=6000), _slot("slot2", max_price=None)]
    intent_id = _create(conn, slots, marker, max_total=None, now=T)
    assert _rows_with(conn, intent_id, marker) == 1

    error = None
    try:
        register_mandate(conn, intent_id, user_id="usr_01", now=_at("2026-10-11T07:00:01Z"))
    except MandateRejected as e:
        error = e
    assert error is not None, "unbounded, expiring mandate was registered"
    assert error.reasons == [Reason.UNBOUNDED, Reason.EXPIRES_TOO_SOON], (
        "register reasons not all reported in fixed order"
    )
    assert _column(conn, intent_id, "status") == "DRAFT"


def test_register_other_users_mandate_raises_not_found(conn):
    owner, other = _user(), _user()
    marker = _marker()
    intent_id = _create(conn, [_slot("slot1")], marker, user_id=owner)
    assert _rows_with(conn, intent_id, marker) == 1
    assert _column(conn, intent_id, "user_id") == owner
    assert _column(conn, intent_id, "status") == "DRAFT"

    error = None
    try:
        register_mandate(conn, intent_id, user_id=other)
    except MandateNotFound as e:
        error = e
    assert error is not None, "another user's mandate was registered"
    assert _column(conn, intent_id, "status") == "DRAFT" and _log_reasons(conn, intent_id) == [
        "created"
    ], "register wrote a change for another user"
    # The refusal is about the user, not the mandate.
    challenge = register_mandate(conn, intent_id, user_id=owner)
    assert len(challenge) == 32, "owner could not register their own mandate"


# --- revision 3: edit_draft (expires_at and seller_allowlist while DRAFT) ---


def _draft(conn, **fields) -> tuple[str, str]:
    """A bounded one-slot DRAFT created at T for a fresh user; returns (intent_id, user)."""
    user = _user()
    marker = _marker()
    intent_id = _create(conn, [_slot("slot1")], marker, user_id=user, now=T, **fields)
    assert _rows_with(conn, intent_id, marker) == 1
    return intent_id, user


def test_edit_expires_at_stored_in_signed_form(conn):
    intent_id, user = _draft(conn)
    changes = {"expires_at": "2026-10-12T18:00:00.900+08:00"}
    edit_draft(conn, intent_id, user_id=user, changes=changes, now=T)
    assert _column(conn, intent_id, "expires_at") == "2026-10-12T10:00:00Z", (
        "expires_at is not stored in the signed form"
    )
    assert _log_reasons(conn, intent_id) == ["created"], "an edit wrote a log row"


def test_edit_expires_at_without_offset_rejected(conn):
    intent_id, user = _draft(conn)

    error = None
    try:
        # Two days ahead, so it is in range whatever the machine's local time zone.
        changes = {"expires_at": "2026-10-12T10:00:00"}
        edit_draft(conn, intent_id, user_id=user, changes=changes, now=T)
    except ValidationError as e:
        error = e
    assert error is not None, "expires_at without an offset was accepted"
    assert "expires_at needs an offset" in str(error)
    assert _column(conn, intent_id, "expires_at") == "2026-10-11T08:00:00Z"


def test_edit_expires_at_too_soon_rejected(conn):
    intent_id, user = _draft(conn)
    edit_draft(conn, intent_id, user_id=user, changes={"expires_at": "2026-10-10T09:00:00Z"}, now=T)
    assert _column(conn, intent_id, "expires_at") == "2026-10-10T09:00:00Z", (
        "expires_at of exactly 1 hour was not stored"
    )

    error = None
    try:
        changes = {"expires_at": "2026-10-10T08:59:59Z"}
        edit_draft(conn, intent_id, user_id=user, changes=changes, now=T)
    except MandateRejected as e:
        error = e
    assert error is not None, "expires_at under 1 hour was accepted"
    assert error.reasons == [Reason.EXPIRES_TOO_SOON]
    assert _column(conn, intent_id, "expires_at") == "2026-10-10T09:00:00Z"


def test_edit_expires_at_too_late_rejected(conn):
    intent_id, user = _draft(conn)
    edit_draft(conn, intent_id, user_id=user, changes={"expires_at": "2026-11-09T08:00:00Z"}, now=T)
    assert _column(conn, intent_id, "expires_at") == "2026-11-09T08:00:00Z", (
        "expires_at of exactly 30 days was not stored"
    )

    error = None
    try:
        changes = {"expires_at": "2026-11-09T08:00:01Z"}
        edit_draft(conn, intent_id, user_id=user, changes=changes, now=T)
    except MandateRejected as e:
        error = e
    assert error is not None, "expires_at past 30 days was accepted"
    assert error.reasons == [Reason.EXPIRES_TOO_LATE]
    assert _column(conn, intent_id, "expires_at") == "2026-11-09T08:00:00Z"


def test_edit_seller_allowlist_sorted_and_deduped(conn):
    intent_id, user = _draft(conn, seller_allowlist=None)
    changes = {"seller_allowlist": ["sel_07", "sel_03", "sel_07"]}
    edit_draft(conn, intent_id, user_id=user, changes=changes, now=T)
    assert _column(conn, intent_id, "seller_allowlist") == ["sel_03", "sel_07"], (
        "seller_allowlist is not sorted on edit"
    )


def test_edit_seller_allowlist_to_null_stores_sql_null(conn):
    intent_id, user = _draft(conn, seller_allowlist=["sel_03"])
    assert _column(conn, intent_id, "seller_allowlist") == ["sel_03"]
    edit_draft(conn, intent_id, user_id=user, changes={"seller_allowlist": None}, now=T)
    # JSON null also reads back as None through psycopg, so ask SQL, which tells them apart.
    query = "SELECT seller_allowlist IS NULL FROM mandates WHERE intent_id = %s"
    assert conn.execute(query, [intent_id]).fetchone()[0] is True, (
        "null seller_allowlist is not stored as SQL null"
    )


def test_edit_empty_seller_allowlist_rejected(conn):
    intent_id, user = _draft(conn, seller_allowlist=["sel_03"])

    error = None
    try:
        edit_draft(conn, intent_id, user_id=user, changes={"seller_allowlist": []}, now=T)
    except ValidationError as e:
        error = e
    assert error is not None, "empty seller_allowlist was accepted on edit"
    assert "seller_allowlist must not be empty" in str(error)
    assert _column(conn, intent_id, "seller_allowlist") == ["sel_03"]


def test_edit_registered_mandate_rejected(conn):
    intent_id, user = _draft(conn)
    register_mandate(conn, intent_id, user_id=user, now=_at("2026-10-10T08:00:01Z"))

    error = None
    try:
        changes = {"expires_at": "2026-10-10T20:00:00Z"}
        edit_draft(conn, intent_id, user_id=user, changes=changes, now=_at("2026-10-10T08:00:02Z"))
    except MandateRejected as e:
        error = e
    # A signed field changed after register would make the challenge differ from the row.
    assert error is not None, "REGISTERED mandate was edited"
    assert error.reasons == [Reason.NOT_DRAFT]
    assert _column(conn, intent_id, "expires_at") == "2026-10-11T08:00:00Z"
    assert _column(conn, intent_id, "status") == "REGISTERED"


def test_edit_expired_draft_is_persisted_as_expired(conn):
    intent_id, user = _draft(conn)

    error = None
    try:
        # At the stored expiry instant; the new value is in range of that `now`.
        changes = {"expires_at": "2026-10-13T08:00:00Z"}
        edit_draft(conn, intent_id, user_id=user, changes=changes, now=_at("2026-10-11T08:00:00Z"))
    except TransitionRejected as e:
        error = e
    assert error is not None, "expired draft was edited"
    assert error.reason == lifecycle.Reason.EXPIRED
    # Read back after the edit's transaction has ended: a move rolled back by a raise inside
    # the transaction reads as DRAFT here.
    assert _column(conn, intent_id, "status") == "EXPIRED", "EXPIRED move was not persisted on edit"
    assert _column(conn, intent_id, "expires_at") == "2026-10-11T08:00:00Z"
    logged = conn.execute(
        "SELECT reason, from_status, actor FROM mandate_log WHERE intent_id = %s ORDER BY log_id",
        [intent_id],
    ).fetchall()
    assert logged == [("created", None, "user"), ("expired", "DRAFT", "platform_ops")]


def test_edit_other_users_mandate_raises_not_found(conn):
    intent_id, owner = _draft(conn)
    changes = {"expires_at": "2026-10-12T08:00:00Z"}

    error = None
    try:
        edit_draft(conn, intent_id, user_id=_user(), changes=changes, now=T)
    except MandateNotFound as e:
        error = e
    assert error is not None, "another user's mandate was edited"
    assert _column(conn, intent_id, "expires_at") == "2026-10-11T08:00:00Z"
    edit_draft(conn, intent_id, user_id=owner, changes=changes, now=T)
    assert _column(conn, intent_id, "expires_at") == "2026-10-12T08:00:00Z", (
        "owner could not edit their own mandate"
    )


def test_edit_unrepresentable_expires_at_rejected(conn):
    intent_id, user = _draft(conn)
    assert _column(conn, intent_id, "expires_at") == "2026-10-11T08:00:00Z"

    cases = [
        ("past year 9999 in UTC", "9999-12-31T23:30:00-01:00"),
        ("before year 1 in UTC", "0001-01-01T00:30:00+01:00"),
        ("in year 999", "0999-12-31T23:59:59Z"),
    ]
    for case, text in cases:
        error = None
        try:
            edit_draft(conn, intent_id, user_id=user, changes={"expires_at": text}, now=T)
        # Broad on purpose: a crash fails the assert below instead of erroring the test.
        except Exception as e:
            error = e
        assert isinstance(error, ValidationError), (
            f"expires_at {case} was not rejected as invalid input"
        )
        assert "expires_at must lie in the years 1000 to 9999 in UTC" in str(error)
        assert _column(conn, intent_id, "expires_at") == "2026-10-11T08:00:00Z"


def test_edit_expiry_only_keeps_seller_allowlist(conn):
    intent_id, user = _draft(conn, seller_allowlist=["sel_07", "sel_03"])
    assert _column(conn, intent_id, "seller_allowlist") == ["sel_03", "sel_07"]

    edit_draft(conn, intent_id, user_id=user, changes={"expires_at": "2026-10-12T08:00:00Z"}, now=T)
    assert _column(conn, intent_id, "expires_at") == "2026-10-12T08:00:00Z", (
        "expiry-only edit did not store expires_at"
    )
    assert _column(conn, intent_id, "seller_allowlist") == ["sel_03", "sel_07"], (
        "an expiry-only edit changed seller_allowlist"
    )


def test_edit_draft_with_unreadable_expiry_rejected(conn):
    intent_id, user = _draft(conn, seller_allowlist=["sel_03"])
    conn.execute("UPDATE mandates SET expires_at = 'not a time' WHERE intent_id = %s", [intent_id])
    assert _column(conn, intent_id, "expires_at") == "not a time"

    error = None
    try:
        edit_draft(conn, intent_id, user_id=user, changes={"seller_allowlist": ["sel_07"]}, now=T)
    except TransitionRejected as e:
        error = e
    assert error is not None, "edit of a draft with an unreadable expiry went through"
    assert error.reason == lifecycle.Reason.INVALID_EXPIRES_AT and error.move is None
    assert _column(conn, intent_id, "seller_allowlist") == ["sel_03"]
    assert _column(conn, intent_id, "status") == "DRAFT"
    assert _log_reasons(conn, intent_id) == ["created"]


def test_empty_edit_on_expired_draft_is_persisted_as_expired(conn):
    intent_id, user = _draft(conn)
    assert _column(conn, intent_id, "status") == "DRAFT"
    stored = _column(conn, intent_id, "expires_at")
    deadline = _at(stored)

    error = None
    try:
        edit_draft(conn, intent_id, user_id=user, changes={}, now=deadline)
    except TransitionRejected as e:
        error = e
    assert error is not None, "expired draft accepted an empty edit"
    assert error.reason == lifecycle.Reason.EXPIRED
    assert _column(conn, intent_id, "status") == "EXPIRED", (
        "EXPIRED move was not persisted on an empty edit"
    )
    assert _log_reasons(conn, intent_id) == ["created", "expired"]
    assert _column(conn, intent_id, "expires_at") == stored
