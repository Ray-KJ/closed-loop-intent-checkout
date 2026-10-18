"""Runs: one row per run of a mandate's request (D15, contracts §5 "Run")

A run is a job row that the background worker picks up; `running` is queued or in-progress
work. `run_seq` orders runs, so a mandate's latest run is its highest `run_seq`, never its
latest `started_at` (two runs can start at the same instant). A partial unique index allows
at most one running run per mandate, however two requests overlap. `runs_shape` holds the
contract's run shape: `outcome` only on a completed run, and `reason` only from the listed
values for `checkout_failed`, `stopped` and `failed`. The check is wrapped in `IS TRUE`:
Postgres accepts a row whose check gives NULL, and `IN` on a null `outcome` or `reason`
gives NULL, so without the wrap a missing outcome or reason would be stored.

Revision ID: 0006
Revises: 0005
Create Date: 2026-10-18
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

_ONE_RUNNING_RUN = (
    "CREATE UNIQUE INDEX runs_one_running ON runs (intent_id) WHERE state = 'running'"
)
_RUN_SHAPE = """
    ALTER TABLE runs ADD CONSTRAINT runs_shape CHECK ((
        (state = 'running' AND outcome IS NULL AND reason IS NULL AND ended_at IS NULL)
        OR (state = 'completed' AND ended_at IS NOT NULL AND (
               (outcome IN ('checked_out', 'awaiting_approval', 'blocked', 'no_match')
                AND reason IS NULL)
            OR (outcome = 'checkout_failed' AND reason IN ('insufficient_funds', 'cart_changed'))
            OR (outcome = 'stopped' AND reason IN ('expired', 'revoked'))))
        OR (state = 'failed' AND ended_at IS NOT NULL AND outcome IS NULL
            AND reason IN ('llm_unavailable', 'internal_error'))
    ) IS TRUE)
"""


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE runs (
            run_seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            run_id text NOT NULL UNIQUE,
            intent_id text NOT NULL REFERENCES mandates,
            trigger text NOT NULL CHECK (trigger IN ('user', 'price_drop')),
            state text NOT NULL,
            outcome text,
            reason text,
            started_at timestamptz NOT NULL,
            ended_at timestamptz
        )
        """
    )
    op.execute(_ONE_RUNNING_RUN)  # rule: one_running_run
    op.execute(_RUN_SHAPE)  # rule: run_shape
    op.execute("CREATE INDEX runs_intent_seq ON runs (intent_id, run_seq)")


def downgrade() -> None:
    raise NotImplementedError(
        "Migrations go forward only. Rebuild the database instead of downgrading."
    )
