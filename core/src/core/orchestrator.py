"""The orchestrator: start a user's run, and execute a run (D6, D7, D15, contracts §4 "Runs
and watching", §5 "Events stream").

start_user_run is `/run`'s write: in one transaction it locks the caller's mandate and
refuses it with the first failing reason, in this order: a terminal status
(`terminal_state`); an expired DRAFT, REGISTERED or APPROVED mandate (`expired`, unreadable
`expires_at` included, as the read side decides it), whose move to EXPIRED is committed
although the request is refused (D16); a status other than APPROVED (`not_allowed`); a run
already in progress (`run_in_progress`). Otherwise it stores a running `user` run.

execute_run executes one running run, in plain code in a fixed order (D7): the agent loop,
pricing from the database, the rules plus the judge, then the outcome. The agent only
proposes; Core checks each proposal and runs it (D6). Every event is written as it happens,
each its own commit, so a reader sees progress. A crash anywhere fails the run as
`internal_error`. Three kinds of error escape the background task instead, where the
server logs them: getting the connection, reading the run, and recording the failure
(`fail_run` refusing a run that has already completed included). Such a run stays
`running` until a worker exists (Q3's cost). No claim is taken on the run yet: the worker
task adds one (Q3).

Not built yet: checkout, and so any outcome but `blocked` after a check; those runs fail
as `internal_error` until the checkout step lands.

Lines marked `# rule:` are each guarded by a deletion test.
"""

import itertools
from collections.abc import Callable, Mapping
from datetime import UTC, datetime

import httpx
from psycopg import Connection
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from core import carts, catalog, check, events, intents, runs
from core.agent import Agent
from core.checkout_gate import TERMINAL_STATES
from core.lifecycle import Move
from core.mandates import PickItem, Slot, _format_time, _lock_own, _record_move, check_pick

MAX_STEPS = 12

_KINDS = frozenset({"search", "pick"})
_READ_RUN = "SELECT run_id, intent_id, trigger, state FROM runs WHERE run_id = %s"
_READ_MANDATE = f"SELECT {intents._COLUMNS} FROM mandates WHERE intent_id = %s"
_READ_STATUS = "SELECT status FROM mandates WHERE intent_id = %s"
_READ_SELLERS = (
    "SELECT v.variant_id, p.seller_id FROM variants v"
    " JOIN products p ON p.product_id = v.product_id WHERE v.variant_id = ANY(%s)"
)

# What fails a run as internal_error instead of escaping the background task.
_RUN_CRASHES = (
    Exception,  # rule: crash_fails_run
)


class RunRefused(Exception):
    """The mandate may not start a run; `reason` is the 409's reason."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def start_user_run(conn: Connection, intent_id: str, *, user_id: str, now: datetime) -> str:
    """Store a running `user` run of the caller's mandate and return its run_id.

    Raises MandateNotFound for a missing mandate or another user's (D37), and RunRefused
    with the first failing reason; nothing is written then, except an expired mandate's
    move to EXPIRED.
    """
    with conn.transaction():
        row = _lock_own(conn, intent_id, user_id)
        reason = _refusal(conn, row, now)
        if reason is None:
            try:
                return runs.start_run(conn, intent_id, trigger="user", now=now)
            except runs.RunInProgress as e:
                raise RunRefused("run_in_progress") from e
    # Raised outside the block, so an EXPIRED move is committed, not rolled back.
    raise RunRefused(reason)


def _refusal(conn: Connection, row: Mapping, now: datetime) -> str | None:
    """The first failing reason, or None; persists and logs the move of an expired mandate."""
    status = row["status"]
    expired = intents._expired(row, now)
    if expired:
        expiry = Move(status, "EXPIRED", "platform_ops")
        _record_move(conn, row["intent_id"], expiry, "expired", now)  # rule: run_expiry_persisted
    reasons = [
        "terminal_state" if status in TERMINAL_STATES else None,  # rule: run_terminal
        "expired" if expired else None,  # rule: run_expired
        "not_allowed" if status != "APPROVED" else None,  # rule: run_approved_only
    ]
    return next((reason for reason in reasons if reason is not None), None)


def execute_run(
    pool: ConnectionPool,
    run_id: str,
    *,
    agent: Agent,
    llm: httpx.Client,
    clock: Callable[[], datetime],
) -> None:
    """Execute a running run to its end, on a connection of its own from `pool`.

    A run that is missing or no longer running is left alone. Any error while executing
    fails the run as `internal_error` with a `run.failed` event. An error getting the
    connection, reading the run, or recording the failure propagates, and the run stays
    `running`.
    """
    with pool.connection() as conn:
        run = conn.cursor(row_factory=dict_row).execute(_READ_RUN, [run_id]).fetchone()
        if run is None or run["state"] != "running":
            return
        try:
            _drive(conn, run, agent=agent, llm=llm, clock=clock)
        except _RUN_CRASHES:
            if conn.info.transaction_status != TransactionStatus.IDLE:
                conn.rollback()
            at = clock()
            runs.fail_run(conn, run_id, reason="internal_error", now=at)
            data = {"run_id": run_id, "reason": "internal_error", "at": _stamp(at)}
            _append(conn, run, events.RUN_FAILED, data, at)


def _drive(
    conn: Connection,
    run: Mapping,
    *,
    agent: Agent,
    llm: httpx.Client,
    clock: Callable[[], datetime],
) -> None:
    run_id, intent_id = run["run_id"], run["intent_id"]
    mandate = conn.cursor(row_factory=dict_row).execute(_READ_MANDATE, [intent_id]).fetchone()
    at = clock()
    started = {"run_id": run_id, "intent_id": intent_id, "trigger": run["trigger"]}
    _append(conn, run, events.RUN_STARTED, {**started, "at": _stamp(at)}, at)

    history: list[dict] = []
    pick = None
    steps = itertools.count(1)
    steps = itertools.islice(steps, MAX_STEPS)  # rule: step_cap
    for step in steps:
        proposal = agent.step(
            {
                "slots": mandate["slots"],
                "max_total": mandate["max_total"],
                "seller_allowlist": mandate["seller_allowlist"],
                "history": history,
            }
        )
        rejections = _rejections(conn, mandate["slots"], proposal)
        accepted = not rejections
        results = _search(conn, proposal) if accepted and proposal["kind"] == "search" else []
        at = clock()
        data = {
            "run_id": run_id,
            "step": step,
            "proposal": proposal,
            "accepted": accepted,
            "rejections": rejections,
            "results": results,
            "at": _stamp(at),
        }
        _append(conn, run, events.AGENT_STEP, data, at)
        history.append({"proposal": proposal, "results": results})
        if accepted and proposal["kind"] == "pick":
            pick = proposal
            break  # rule: pick_ends_loop

    if pick is None:
        _complete(conn, run, "no_match", clock)
        return

    cart = carts.price_cart(conn, intent_id, pick["items"])
    verdict = check.check_cart(conn, mandate, cart, llm=llm, now=clock())
    cart_hash = carts.record_check(conn, intent_id, cart, verdict, now=clock())
    at = clock()
    data = {"run_id": run_id, "cart_hash": cart_hash, "overall": verdict["overall"]}
    _append(conn, run, events.CHECK_DONE, {**data, "at": _stamp(at)}, at)

    blocks = mandate["mode"] == "autonomous" and verdict["overall"] != "pass"
    outcome = None
    outcome = "blocked" if blocks else outcome  # rule: blocked_when_not_pass
    if outcome is None:
        raise NotImplementedError("checkout and confirm-mode outcomes are not built yet")
    _complete(conn, run, outcome, clock)


def _rejections(conn: Connection, slots: list[dict], proposal: dict) -> list[dict]:
    """Why the proposal is not executed: `[]` when it is accepted."""
    kind = proposal.get("kind")
    found: list[dict] = []
    found = [{"code": "unknown_kind"}] if kind not in _KINDS else found  # rule: unknown_kind
    found = _check_pick(conn, slots, proposal) if kind == "pick" else found  # rule: pick_checked
    return found


def _check_pick(conn: Connection, slots: list[dict], proposal: dict) -> list[dict]:
    """mandates.check_pick over the pick, with its variants' sellers read from the catalog.
    A malformed pick raises pydantic's ValidationError (C28 g)."""
    models = [Slot.model_validate(slot) for slot in slots]
    items = [PickItem.model_validate(item) for item in proposal["items"]]
    variant_ids = [item.variant_id for item in items]
    sellers = dict(conn.execute(_READ_SELLERS, [variant_ids]).fetchall())
    return check_pick(models, items, sellers)


def _search(conn: Connection, proposal: dict) -> list[dict]:
    """Run an accepted search: its products in the section 5 product shape."""
    filters = catalog.SearchFilters.model_validate(proposal["filters"])
    return [product.model_dump() for product in catalog.search_catalog(conn, filters)]


def _complete(conn: Connection, run: Mapping, outcome: str, clock: Callable[[], datetime]) -> None:
    at = clock()
    runs.complete_run(conn, run["run_id"], outcome=outcome, now=at)
    status = conn.execute(_READ_STATUS, [run["intent_id"]]).fetchone()[0]
    data = {
        "run_id": run["run_id"],
        "outcome": outcome,
        "reason": None,
        "status": status,
        "order_id": None,
        "at": _stamp(at),
    }
    _append(conn, run, events.RUN_COMPLETED, data, at)


def _append(conn: Connection, run: Mapping, event: str, data: dict, at: datetime) -> None:
    events.append_event(conn, run["intent_id"], run["run_id"], event, data, at=at)


def _stamp(at: datetime) -> str:
    return _format_time(at.astimezone(UTC))
