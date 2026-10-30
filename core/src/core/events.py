"""Run events: store a run's progress and read the latest run's (D15, D39, contracts §5
"Events stream", "Intent detail").

append_event is package-internal: the orchestrator writes each event as it happens, each
committed at once so a reader sees progress, except a run's final event (`run.completed`,
`run.failed`), which commits in the same transaction as the run's end, so a run read as
ended always has its final event (C38). Its returned `event_id` is the
event's stream `id`, increasing across all of a mandate's runs. read_events answers the
events of the mandate's latest run (highest `run_seq`) in id order, `[]` when it has none;
a missing mandate has no run, so it is `[]` too, never an error.

Lines marked `# rule:` are each guarded by a deletion test.
"""

from datetime import datetime

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

RUN_STARTED = "run.started"
AGENT_STEP = "agent.step"
CHECK_DONE = "check.done"
RUN_COMPLETED = "run.completed"
RUN_FAILED = "run.failed"

_INSERT_EVENT = (
    "INSERT INTO run_events (intent_id, run_id, event, data, at)"
    " VALUES (%s, %s, %s, %s, %s) RETURNING event_id"
)
_LATEST_RUN_ID = (
    "SELECT run_id FROM runs WHERE intent_id = %(intent_id)s ORDER BY run_seq DESC LIMIT 1"
)
_READ_EVENTS = (
    "SELECT event_id, event, data FROM run_events WHERE intent_id = %(intent_id)s"
    f" AND run_id = ({_LATEST_RUN_ID})"  # rule: events_latest_run_only
    " ORDER BY event_id"
)


def append_event(
    conn: Connection, intent_id: str, run_id: str, event: str, data: dict, *, at: datetime
) -> int:
    """Store one event of the run and return its event_id."""
    return conn.execute(_INSERT_EVENT, [intent_id, run_id, event, Jsonb(data), at]).fetchone()[0]


def read_events(conn: Connection, intent_id: str) -> list[dict]:
    """The latest run's events, `{"id", "event", "data"}`, oldest first; `[]` if no run."""
    rows = conn.cursor(row_factory=dict_row).execute(_READ_EVENTS, {"intent_id": intent_id})
    return [
        {"id": row["event_id"], "event": row["event"], "data": row["data"]}
        for row in rows.fetchall()
    ]
