"""Run events: the progress of every run, stored with it (D15, D39, contracts §5 "Events stream")

One row per event, written as it happens, so a reader that reconnects loses nothing.
`event_id` is the event's `id` on the stream: an identity column, so it increases across all
of a mandate's runs. `event` is one of the contract's five names, and `data` its payload.

Revision ID: 0008
Revises: 0007
Create Date: 2026-10-22
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE run_events (
            event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            intent_id text NOT NULL REFERENCES mandates,
            run_id text NOT NULL REFERENCES runs (run_id),
            event text NOT NULL CHECK (event IN (
                'run.started', 'agent.step', 'check.done', 'run.completed', 'run.failed'
            )),
            data jsonb NOT NULL,
            at timestamptz NOT NULL
        )
        """
    )
    op.execute("CREATE INDEX run_events_intent_event ON run_events (intent_id, event_id)")


def downgrade() -> None:
    raise NotImplementedError(
        "Migrations go forward only. Rebuild the database instead of downgrading."
    )
