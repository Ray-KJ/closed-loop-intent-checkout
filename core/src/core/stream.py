"""The events stream: a mandate's stored run events as server-sent events (D15, D39, contracts
§5 "Events stream").

event_stream polls `run_events` and yields text chunks for `GET /intents/{id}/events`. With
no `Last-Event-ID` it sends the latest run's events, then every later event of the mandate,
so a price-drop run started during the stream flows on it too; with one, every event of the
mandate after that id, across runs. `event_id` is the stream's `id`: it increases across all
of a mandate's runs, and only one run of a mandate writes at a time, so "every id above the
last one sent" misses none. A `: keep-alive` comment goes out once `keepalive_s` passes with
nothing written. The stream ends once the mandate is not watching and the latest run's
terminal event has been sent (or the mandate has no run); a blocked run keeps watching (C22).

The iterator is async. A sync one would hold one of AnyIO's 40 threadpool threads for the
whole life of each open page, and every sync route shares that pool, so open run screens
would stall the API. Each poll instead runs in a worker thread (`anyio.to_thread.run_sync`)
on one pool connection, given back before the sleep (`anyio.sleep`), so an idle stream holds
neither a thread nor a connection. A failed poll is not caught: the iterator raises, the
response ends, and the page reconnects with `Last-Event-ID`.

Lines marked `# rule:` are each guarded by a deletion test.
"""

import json
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from functools import partial
from typing import NamedTuple

import anyio
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from core import events, intents, runs

_READ_MANDATE = f"SELECT {intents._COLUMNS} FROM mandates WHERE intent_id = %s"
_LATEST_SEQ = "SELECT run_seq FROM runs WHERE intent_id = %s ORDER BY run_seq DESC LIMIT 1"
_TERMINAL_ID = "SELECT max(event_id) FROM run_events WHERE run_id = %s AND event = ANY(%s)"
_TERMINAL = [events.RUN_COMPLETED, events.RUN_FAILED]
_NEW_EVENTS = (
    "SELECT e.event_id, e.event, e.data FROM run_events e JOIN runs r ON r.run_id = e.run_id"
    " WHERE e.intent_id = %(intent_id)s"  # rule: events_own_mandate_only
    " AND e.event_id > %(cursor)s"  # rule: resume_after_last_id
    " AND r.run_seq >= %(floor)s"  # rule: replay_latest_run_only
    " ORDER BY e.event_id"  # rule: events_in_id_order
)


class _Poll(NamedTuple):
    watching: bool
    has_run: bool
    terminal_id: int | None
    rows: list[dict]


async def event_stream(
    pool: ConnectionPool,
    intent_id: str,
    *,
    last_event_id: int | None,
    clock: Callable[[], datetime],
    poll_s: float,
    keepalive_s: float,
) -> AsyncIterator[str]:
    """The stream's chunks, until the contract's closing rule holds."""
    floor = await anyio.to_thread.run_sync(_latest_seq, pool, intent_id)
    floor = 0 if last_event_id is not None else floor  # rule: resume_spans_runs
    cursor = last_event_id if last_event_id is not None else 0
    last_write = anyio.current_time()
    while True:
        poll = await anyio.to_thread.run_sync(
            partial(_poll, pool, intent_id, cursor=cursor, floor=floor, clock=clock)
        )
        for row in poll.rows:
            yield _chunk(row)
            last_write = anyio.current_time()
            cursor = row["event_id"]  # rule: cursor_advances
        # The latest run's terminal event at or below the cursor was sent on this stream or
        # before a resume's Last-Event-ID; the floor never hides the latest run's events.
        terminal_sent = poll.terminal_id is not None and poll.terminal_id <= cursor
        terminal_sent = terminal_sent or not poll.has_run  # rule: no_run_closes
        done = True
        done = done and not poll.watching  # rule: open_while_watching
        done = done and terminal_sent  # rule: close_after_terminal_event
        closing = False
        closing = done  # rule: close_when_done
        if closing:
            return
        if anyio.current_time() - last_write >= keepalive_s:
            last_write = anyio.current_time()
            yield ": keep-alive\n\n"  # rule: keep_alive
        await anyio.sleep(poll_s)


def _latest_seq(pool: ConnectionPool, intent_id: str) -> int:
    """The latest run's run_seq, or 0 (no floor) when the mandate has no run."""
    with pool.connection() as conn:
        row = conn.execute(_LATEST_SEQ, [intent_id]).fetchone()
    return row[0] if row is not None else 0


def _poll(
    pool: ConnectionPool,
    intent_id: str,
    *,
    cursor: int,
    floor: int,
    clock: Callable[[], datetime],
) -> _Poll:
    """One poll on one connection: the state first, then the new events, so a terminal
    event committed before the state read is among this poll's events."""
    with pool.connection() as conn:
        row = conn.cursor(row_factory=dict_row).execute(_READ_MANDATE, [intent_id]).fetchone()
        watching = intents.watching(conn, row, now=clock())
        latest = runs.latest_run(conn, intent_id)
        terminal_id = None
        if latest is not None:
            found = conn.execute(_TERMINAL_ID, [latest["run_id"], _TERMINAL]).fetchone()
            terminal_id = found[0]
        params = {"intent_id": intent_id, "cursor": cursor, "floor": floor}
        rows = conn.cursor(row_factory=dict_row).execute(_NEW_EVENTS, params).fetchall()
    return _Poll(watching, latest is not None, terminal_id, rows)


def _chunk(row: dict) -> str:
    """One event: JSON never holds a raw newline, so one `data:` line always suffices."""
    return f"id: {row['event_id']}\nevent: {row['event']}\ndata: {json.dumps(row['data'])}\n\n"
