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
each its own commit, so a reader sees progress, except the run's final event
(`run.completed` or `run.failed`): it commits in one transaction with the run's end, so a
run read as ended always has it (C38). That transaction locks the mandate `FOR KEY SHARE`
before the run row, the mandate-first order `/run` and the price drop keep (C27). An agent
the LLM service cannot answer for (LLMUnavailable from `/agent/step`) fails the run as
`llm_unavailable`; any other crash anywhere fails it as `internal_error`. LLMUnavailable
from `/judge` never fails a run: check.py contains it as `exception` rows. Three kinds of
error escape the background task instead, where the server logs them: getting the
connection, reading the run, and recording the failure (`fail_run` refusing a run another
process has already ended included).
Such a run stays `running` until Core next starts, whose startup fails it as
`internal_error` (runs.fail_interrupted). No claim is taken on the run yet: the worker
task adds one (Q3).

Each step's proposal is checked before it runs (contracts §5 "Core ↔ LLM service"). An
unknown kind is `unknown_kind`. A search's filters are parsed strictly: each failing key
gets one `invalid_filters` entry naming it, by key in code-point order, or one naming
`filters` when there is no object; the colour is checked against the catalog only once the
other keys pass. A pick whose `items` is not a list is one `invalid_pick`; otherwise each
malformed item is one `invalid_pick` with its position, in item order, and the pick checks
run only when no item is malformed. A rejected step is logged and counts toward the cap.
Every history entry the agent gets is `{proposal, results, rejections}`, `rejections` being
the step event's own list. Every run leaves out of its search results, read once before
the first step, each product an earlier run of the same mandate failed on a row about the
product itself (`<slot>.hard.category`, `<slot>.soft.*`; carts.failed_products, C23); a
pick of a left-out product is priced and checked like any other. Every search of a run
also keeps only products of the mandate's `seller_allowlist` (any seller when it is null),
inside the search, before the ranking and the cap (C37).

After the check, the outcome: an autonomous run whose verdict is not `pass`, and a confirm
run whose verdict is `fail`, end `blocked` and keep watching (C39); any other confirm run
ends `awaiting_approval`, paid later only through `/approve-cart` and its stored approval
record (D23); an autonomous pass checks out. Checkout is checkout.checkout's one
transaction, on the run's connection. Its refusals map to the contract's outcomes:
`insufficient_funds` to `checkout_failed`/`insufficient_funds`; a price change
(`cart_hash_mismatch`) or stock gone (`out_of_stock`) to `checkout_failed`/`cart_changed`
(D14); a lifecycle refusal is read again as a stop. Any other refusal fails the run as
`internal_error`.

A run stops between steps: before each agent step, after the loop (before pricing), and
before ending `blocked` or `awaiting_approval`, it reads the mandate unlocked and ends
`completed`/`stopped` with reason `revoked` (REVOKED) or `expired` (EXPIRED, or past
`expires_at`, an unreadable one included). A stop never moves the mandate, so a run stopped
for expiry between steps leaves it APPROVED; a run that finds any other status fails as
`internal_error`: no route can move it there during a run, since `/approve-cart` refuses
while a run is in progress (C39), so only a hand edit of the database can. On the
autonomous-pass path checkout's lock decides instead: its refusal of a revoked or expired
mandate ends the run `stopped`.

Lines marked `# rule:` are each guarded by a deletion test.
"""

import itertools
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime

import httpx
from psycopg import Connection
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import ValidationError

from core import carts, catalog, check, checkout, events, intents, payment, runs
from core.agent import Agent
from core.checkout_gate import TERMINAL_STATES, CheckoutRejected
from core.checkout_gate import Reason as CheckoutReason
from core.lifecycle import Move, TransitionRejected
from core.llm import LLMUnavailable
from core.mandates import PickItem, Slot, _format_time, _lock_own, _record_move, check_pick

MAX_STEPS = 12

_KINDS = frozenset({"search", "pick"})
_READ_RUN = "SELECT run_id, intent_id, trigger, state FROM runs WHERE run_id = %s"
_READ_MANDATE = f"SELECT {intents._COLUMNS} FROM mandates WHERE intent_id = %s"
_READ_STATUS = "SELECT status FROM mandates WHERE intent_id = %s"
_KEY_SHARE_MANDATE = "SELECT 1 FROM mandates WHERE intent_id = %s FOR KEY SHARE"
_READ_SELLERS = (
    "SELECT v.variant_id, p.seller_id FROM variants v"
    " JOIN products p ON p.product_id = v.product_id WHERE v.variant_id = ANY(%s)"
)

# Checkout refusals that end a run checkout_failed: insufficient_funds, and cart_changed.
_UNFUNDED = frozenset(
    {
        payment.Reason.INSUFFICIENT_FUNDS,  # rule: checkout_failed_insufficient_funds
    }
)
_CART_CHANGED = frozenset(
    {
        CheckoutReason.CART_HASH_MISMATCH,  # rule: price_change_is_cart_changed
        CheckoutReason.OUT_OF_STOCK,  # rule: stock_gone_is_cart_changed
    }
)

# What fails a run as internal_error instead of escaping the background task.
_RUN_CRASHES = (
    Exception,  # rule: crash_fails_run
)


class _Stopped(Exception):
    """The run stops: its mandate is revoked or expired. `reason` is the run's reason."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _MandateMoved(RuntimeError):
    """The stop check found a status a running run cannot be in; the run fails."""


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

    A run that is missing or no longer running is left alone. An agent the LLM service
    cannot answer for fails the run as `llm_unavailable`, and any other error while
    executing as `internal_error`, each with a `run.failed` event. The failure and its
    `run.failed` commit together, so an error recording either rolls both back. An error
    getting the connection, reading the run, or recording the failure propagates, and the
    run stays `running` until Core next starts, whose startup fails it as `internal_error`.
    """
    with pool.connection() as conn:
        run = conn.cursor(row_factory=dict_row).execute(_READ_RUN, [run_id]).fetchone()
        if run is None or run["state"] != "running":
            return
        try:
            _drive(conn, run, agent=agent, llm=llm, clock=clock)
        except _RUN_CRASHES as e:
            if conn.info.transaction_status != TransactionStatus.IDLE:
                conn.rollback()
            reason = "internal_error"
            reason = "llm_unavailable" if isinstance(e, LLMUnavailable) else reason  # noqa: E501  # rule: agent_outage_is_llm_unavailable
            at = clock()
            with conn.transaction():  # rule: run_failure_with_event
                conn.execute(_KEY_SHARE_MANDATE, [run["intent_id"]])  # noqa: E501  # rule: run_failure_locks_mandate
                runs.fail_run(conn, run_id, reason=reason, now=at)
                data = {"run_id": run_id, "reason": reason, "at": _stamp(at)}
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
    try:
        outcome, reason, order_id = _decide(conn, run, mandate, agent=agent, llm=llm, clock=clock)
    except _Stopped as e:
        outcome, reason, order_id = "stopped", e.reason, None
    _complete(conn, run, outcome, clock, reason=reason, order_id=order_id)


def _decide(
    conn: Connection,
    run: Mapping,
    mandate: Mapping,
    *,
    agent: Agent,
    llm: httpx.Client,
    clock: Callable[[], datetime],
) -> tuple[str, str | None, str | None]:
    """The agent loop, the check and the outcome: (outcome, reason, order_id). Raises
    _Stopped when a stop check finds the mandate revoked or expired."""
    run_id, intent_id = run["run_id"], run["intent_id"]
    excluded = carts.failed_products(conn, intent_id)
    history: list[dict] = []
    pick = None
    steps = itertools.count(1)
    steps = itertools.islice(steps, MAX_STEPS)  # rule: step_cap
    for step in steps:
        _halt(conn, intent_id, clock)  # rule: stop_before_step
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
        searches = accepted and proposal["kind"] == "search"
        results = _search(conn, proposal, excluded, mandate["seller_allowlist"]) if searches else []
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
        entry = {"proposal": proposal, "results": results}
        entry["rejections"] = rejections  # rule: history_rejections
        history.append(entry)
        if accepted and proposal["kind"] == "pick":
            pick = proposal
            break  # rule: pick_ends_loop

    _halt(conn, intent_id, clock)  # rule: stop_after_loop
    if pick is None:
        return "no_match", None, None

    cart = carts.price_cart(conn, intent_id, pick["items"])
    verdict = check.check_cart(conn, mandate, cart, llm=llm, now=clock())
    cart_hash = carts.record_check(conn, intent_id, cart, verdict, now=clock())
    at = clock()
    data = {"run_id": run_id, "cart_hash": cart_hash, "overall": verdict["overall"]}
    _append(conn, run, events.CHECK_DONE, {**data, "at": _stamp(at)}, at)

    confirm = mandate["mode"] == "confirm"
    blocks = mandate["mode"] == "autonomous" and verdict["overall"] != "pass"
    fails = confirm and verdict["overall"] == "fail"
    outcome = None
    outcome = "blocked" if blocks else outcome  # rule: blocked_when_not_pass
    outcome = "awaiting_approval" if confirm else outcome  # rule: confirm_awaits_approval
    outcome = "blocked" if fails else outcome  # rule: confirm_fail_blocks
    if outcome is None:
        return _checkout(conn, intent_id, clock)
    _halt(conn, intent_id, clock)  # rule: stop_before_outcome
    return outcome, None, None


def _checkout(
    conn: Connection, intent_id: str, clock: Callable[[], datetime]
) -> tuple[str, str | None, str | None]:
    """Pay the checked cart: (outcome, reason, order_id). A refusal the contract has no
    outcome for re-raises, and the run fails as internal_error."""
    try:
        order_id = checkout.checkout(conn, intent_id, now=clock())
    except payment.PaymentRejected as e:
        if e.reason not in _UNFUNDED:
            raise
        return "checkout_failed", "insufficient_funds", None
    except CheckoutRejected as e:
        if e.reason not in _CART_CHANGED:
            raise
        return "checkout_failed", "cart_changed", None
    except TransitionRejected:
        reason = None
        reason = _stop_reason(conn, intent_id, clock())  # rule: checkout_refusal_stops
        if reason is None:
            raise
        return "stopped", reason, None
    return "checked_out", None, order_id


def _halt(conn: Connection, intent_id: str, clock: Callable[[], datetime]) -> None:
    """Raise _Stopped when the mandate is revoked or expired; return when it is APPROVED."""
    reason = _stop_reason(conn, intent_id, clock())
    if reason is not None:
        raise _Stopped(reason)


def _stop_reason(conn: Connection, intent_id: str, now: datetime) -> str | None:
    """Why the run must stop, read from the mandate unlocked: `revoked`, `expired`, or None
    while it is APPROVED and not expired. Writes nothing. Any other status raises
    _MandateMoved."""
    row = conn.cursor(row_factory=dict_row).execute(_READ_MANDATE, [intent_id]).fetchone()
    status = row["status"]
    expired = status == "EXPIRED" or intents._expired(row, now)
    found = None
    found = "revoked" if status == "REVOKED" else found  # rule: stop_on_revoked
    found = "expired" if expired else found  # rule: stop_on_expiry
    if found is not None:
        return found
    if status == "APPROVED":
        return None
    raise _MandateMoved(status)


def _rejections(conn: Connection, slots: list[dict], proposal: dict) -> list[dict]:
    """Why the proposal is not executed: `[]` when it is accepted."""
    kind = proposal.get("kind")
    found: list[dict] = []
    found = [{"code": "unknown_kind"}] if kind not in _KINDS else found  # rule: unknown_kind
    found = _check_pick(conn, slots, proposal) if kind == "pick" else found  # rule: pick_checked
    found = _check_search(conn, proposal) if kind == "search" else found  # rule: search_checked
    return found


def _check_search(conn: Connection, proposal: dict) -> list[dict]:
    """Why the search may not run: `[]` when it may. Its filters are parsed strictly; each
    failing key gets one `invalid_filters` entry, by key in code-point order (`filters` when
    there is no object). The colour is checked only once the other keys pass. Never raises
    for a bad proposal; database errors propagate."""
    try:
        filters = catalog.SearchFilters.model_validate(
            proposal.get("filters"),
            strict=True,  # rule: filters_strict
        )
    except ValidationError as e:
        fields = [_filter_field(error["loc"]) for error in e.errors()]
        fields = list(dict.fromkeys(fields))
        fields.sort()  # rule: filters_order
        return [{"code": "invalid_filters", "field": field} for field in fields]
    found: list[dict] = []
    found = _color_rejections(conn, filters.color)  # rule: filters_color
    return found


def _filter_field(loc: tuple) -> str:
    """The filter key a validation error names, or `filters` for the whole value."""
    field = None
    field = str(loc[0]) if loc else field  # rule: filters_field_by_key
    field = field if field is not None else "filters"  # rule: filters_whole
    return field


def _color_rejections(conn: Connection, color: str | None) -> list[dict]:
    try:
        catalog.check_color(conn, color)
    except catalog.UnknownFilterValueError:
        return [{"code": "invalid_filters", "field": "color"}]
    return []


def _check_pick(conn: Connection, slots: list[dict], proposal: dict) -> list[dict]:
    """mandates.check_pick over the pick, with its variants' sellers read from the catalog.
    A malformed pick gets `invalid_pick` instead and the semantic checks do not run: one entry
    with no item when `items` is not a list, else one per malformed item, in item order. An
    empty list is not malformed. Never raises for a bad pick; database errors propagate."""
    items = proposal.get("items")
    found: list[dict] = []
    found = [{"code": "invalid_pick"}] if not isinstance(items, list) else found  # noqa: E501  # rule: pick_items_list
    if found:
        return found
    found = [{"code": "invalid_pick", "item": i} for i, x in enumerate(items) if _malformed(x)]  # noqa: E501  # rule: pick_item_shape
    if found:
        return found
    models = [Slot.model_validate(slot) for slot in slots]
    items = [PickItem.model_validate(item) for item in items]
    variant_ids = [item.variant_id for item in items]
    sellers = dict(conn.execute(_READ_SELLERS, [variant_ids]).fetchall())
    return check_pick(models, items, sellers)


def _malformed(item: object) -> bool:
    try:
        PickItem.model_validate(item)
    except ValidationError:
        return True
    return False


def _search(
    conn: Connection, proposal: dict, excluded: Sequence[str], sellers: Sequence[str] | None
) -> list[dict]:
    """Run an accepted search, leaving out `excluded` and keeping only `sellers` (any seller
    when None): its products in the section 5 shape."""
    filters = catalog.SearchFilters.model_validate(proposal["filters"])
    found = catalog.search_catalog(
        conn,
        filters,
        exclude=excluded,
        sellers=sellers,  # rule: run_seller_allowlist
    )
    return [product.model_dump() for product in found]


def _complete(
    conn: Connection,
    run: Mapping,
    outcome: str,
    clock: Callable[[], datetime],
    *,
    reason: str | None = None,
    order_id: str | None = None,
) -> None:
    """End the run and append `run.completed` in one transaction, mandate locked first."""
    at = clock()
    with conn.transaction():  # rule: run_end_with_event
        conn.execute(_KEY_SHARE_MANDATE, [run["intent_id"]])  # rule: run_end_locks_mandate
        runs.complete_run(conn, run["run_id"], outcome=outcome, reason=reason, now=at)
        status = conn.execute(_READ_STATUS, [run["intent_id"]]).fetchone()[0]
        data = {
            "run_id": run["run_id"],
            "outcome": outcome,
            "reason": reason,
            "status": status,
            "order_id": order_id,
            "at": _stamp(at),
        }
        _append(conn, run, events.RUN_COMPLETED, data, at)


def _append(conn: Connection, run: Mapping, event: str, data: dict, at: datetime) -> None:
    events.append_event(conn, run["intent_id"], run["run_id"], event, data, at=at)


def _stamp(at: datetime) -> str:
    return _format_time(at.astimezone(UTC))
