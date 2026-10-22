"""The read side of mandates: the mandate view, the caller's list and the intent detail
(contracts §5 "Response shapes", D22, D36, D37, D38).

Reads only; nothing here writes. `expired` is computed on each read from the clock the
route passes, never saved: true when `now >= expires_at` and the status is DRAFT,
REGISTERED or APPROVED. `signing_options` is rebuilt from the stored row for a REGISTERED
mandate and is null once expired; Core stores no challenge for mandates. Every read answers
only for the caller's own mandate; another user's is not found, like a missing one (D37).

`latest_cart` and `verdict` come from the mandate's newest stored cart, `order_id` from its
order. `run_events` is the latest run's agent steps, from its stored events.
`cart_approval_options` is the request options over that cart's hash (the raw 32-byte
digest) while a confirm-mode mandate can still approve it, and null otherwise.

Lines marked `# rule:` are each guarded by a deletion test.
"""

from collections.abc import Mapping
from datetime import UTC, datetime

from psycopg import Connection
from psycopg.rows import dict_row

from core import carts, events, lifecycle, passkeys, runs
from core.checkout_gate import _parse_expires_at
from core.mandates import MandateNotFound, _format_time, mandate_challenge

_COLUMNS = (
    "intent_id, user_id, raw_request, mode, slots, max_total, seller_allowlist,"
    " expires_at, status, signature, checkout_hash, created_at"
)
_READ_MANDATE = f"SELECT {_COLUMNS} FROM mandates WHERE intent_id = %s"
_LIST_MANDATES = (
    f"SELECT {_COLUMNS} FROM mandates"
    " WHERE user_id = %(user_id)s"  # rule: list_own_only
    " ORDER BY created_at DESC, intent_id DESC"  # rule: list_newest_first
)
_READ_ORDER = "SELECT order_id FROM orders WHERE intent_id = %s"
_READ_APPROVAL = "SELECT 1 FROM approvals WHERE intent_id = %s AND cart_hash = %s"
_READ_LOG = (
    "SELECT intent_id, from_status, to_status, actor, reason, at FROM mandate_log"
    " WHERE intent_id = %s ORDER BY log_id"
)


def mandate_view(conn: Connection, row: Mapping, *, now: datetime) -> dict:
    """The stored mandate in the contract's mandate-view shape, plus `expired` and `watching`."""
    expired = _expired(row, now)
    return {
        "intent_id": row["intent_id"],
        "user_id": row["user_id"],
        "raw_request": row["raw_request"],
        "mode": row["mode"],
        "slots": row["slots"],
        "max_total": row["max_total"],
        "seller_allowlist": row["seller_allowlist"],
        "expires_at": row["expires_at"],
        "status": row["status"],
        "signature": row["signature"],
        "checkout_hash": row["checkout_hash"],
        "created_at": _format_time(row["created_at"].astimezone(UTC)),
        "expired": expired,
        "watching": watching(conn, row, now=now),
    }


def list_mandates(conn: Connection, user_id: str, *, now: datetime) -> list[dict]:
    """The caller's mandate views, newest `created_at` first."""
    rows = conn.cursor(row_factory=dict_row).execute(_LIST_MANDATES, {"user_id": user_id})
    return [mandate_view(conn, row, now=now) for row in rows.fetchall()]


def own_row(conn: Connection, intent_id: str, user_id: str) -> dict:
    """The stored mandate row, unlocked. Raises MandateNotFound for a missing mandate or
    another user's (D37)."""
    row = conn.cursor(row_factory=dict_row).execute(_READ_MANDATE, [intent_id]).fetchone()
    if row is None:
        raise MandateNotFound(intent_id)
    if row["user_id"] != user_id:  # rule: read_owner_only
        raise MandateNotFound(intent_id)
    return row


def intent_detail(conn: Connection, intent_id: str, user_id: str, *, now: datetime) -> dict:
    """The intent detail. Raises MandateNotFound for a missing mandate or another user's."""
    row = own_row(conn, intent_id, user_id)
    expired = _expired(row, now)
    log = conn.cursor(row_factory=dict_row).execute(_READ_LOG, [intent_id]).fetchall()
    latest = carts.latest_cart(conn, intent_id)
    order = conn.execute(_READ_ORDER, [intent_id]).fetchone()
    return {
        "mandate": mandate_view(conn, row, now=now),
        "latest_cart": latest["cart"] if latest is not None else None,
        "verdict": latest["verdict"] if latest is not None else None,
        "log": [
            {
                "intent_id": entry["intent_id"],
                "from": entry["from_status"],
                "to": entry["to_status"],
                "actor": entry["actor"],
                "reason": entry["reason"],
                "at": _format_time(entry["at"].astimezone(UTC)),
            }
            for entry in log
        ],
        "latest_run": runs.latest_run(conn, intent_id),
        "run_events": _run_steps(conn, intent_id),
        "order_id": order[0] if order is not None else None,
        "signing_options": _signing_options(conn, row, expired=expired),
        "cart_approval_options": _cart_approval_options(conn, row, latest, expired=expired),
    }


def _run_steps(conn: Connection, intent_id: str) -> list[dict]:
    """The latest run's steps, in order: the data of its `agent.step` events."""
    entries = events.read_events(conn, intent_id)
    entries = [e for e in entries if e["event"] == events.AGENT_STEP]  # rule: steps_only
    return [e["data"] for e in entries]


def _expired(row: Mapping, now: datetime) -> bool:
    """Whether the mandate has passed `expires_at` while it could still pay (D22)."""
    if row["status"] not in lifecycle.EXPIRING_STATES:  # rule: expired_only_before_payment
        return False
    deadline = _parse_expires_at(row["expires_at"])
    if deadline is None:  # rule: unreadable_expiry_expired
        return True
    return now >= deadline  # rule: expired_at_instant


def _signing_options(conn: Connection, row: Mapping, *, expired: bool) -> dict | None:
    """The request options over the mandate's challenge, so a reload can resume signing."""
    if row["status"] != "REGISTERED":  # rule: signing_options_registered_only
        return None
    if expired:  # rule: options_null_when_expired
        return None
    return passkeys.request_options(conn, row["user_id"], mandate_challenge(row))


def watching(conn: Connection, row: Mapping, *, now: datetime) -> bool:
    """Whether the mandate waits for a price drop: APPROVED, not expired, and its latest run
    ended `no_match` or `blocked` (contracts §4 "Watching", C22)."""
    return runs.is_watching(
        row["status"], expired=_expired(row, now), latest=runs.latest_run(conn, row["intent_id"])
    )


def _cart_approval_options(
    conn: Connection, row: Mapping, latest: Mapping | None, *, expired: bool
) -> dict | None:
    """The request options over the newest cart's hash (the raw 32-byte digest), or None
    unless a confirm-mode APPROVED mandate can still approve it (contracts §5
    `GET /intents/{id}`)."""
    if latest is None:
        return None
    approved = conn.execute(_READ_APPROVAL, [row["intent_id"], latest["cart_hash"]]).fetchone()
    checks = [
        row["mode"] == "confirm",  # rule: opts_confirm_only
        row["status"] == "APPROVED",  # rule: opts_approved_only
        not expired,  # rule: opts_not_expired
        latest["verdict"] is not None,  # rule: opts_has_verdict
        (latest["verdict"] or {}).get("overall") != "fail",  # rule: opts_verdict_not_fail
        approved is None,  # rule: opts_no_approval_yet
    ]
    if not all(checks):
        return None
    challenge = bytes.fromhex(latest["cart_hash"].removeprefix("sha256:"))
    return passkeys.request_options(conn, row["user_id"], challenge)
