"""Mandates: the stored mandate and its lifecycle log (D13, D16, D25, contracts §1, §4)

`slots` and `seller_allowlist` hold the sorted, deduped lists Core wrote (D26);
`seller_allowlist` is SQL null when the mandate has none. `expires_at` is the signed
string, kept exactly as signed. Every status change writes one `mandate_log` row;
`from_status` is null for creation.

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-13
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE mandates (
            intent_id text PRIMARY KEY,
            user_id text NOT NULL,
            raw_request text NOT NULL,
            mode text NOT NULL,
            slots jsonb NOT NULL,
            max_total bigint,
            seller_allowlist jsonb,
            expires_at text NOT NULL,
            status text NOT NULL,
            signature jsonb,
            checkout_hash text,
            created_at timestamptz NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE TABLE mandate_log (
            log_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            intent_id text NOT NULL REFERENCES mandates,
            from_status text,
            to_status text NOT NULL,
            actor text NOT NULL,
            reason text NOT NULL,
            at timestamptz NOT NULL
        )
        """
    )


def downgrade() -> None:
    raise NotImplementedError(
        "Migrations go forward only. Rebuild the database instead of downgrading."
    )
