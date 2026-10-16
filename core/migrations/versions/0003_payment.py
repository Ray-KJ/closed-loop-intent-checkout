"""Payment: wallets, the double-entry ledger, escrow holds (D11, D12, D13, contracts §6)

Balances are never stored: a balance is the sum of its account's ledger entries (D12).
The ledger is append-only in the database itself: triggers refuse UPDATE and DELETE on
both ledger tables. Each guard is its own statement, so a deletion test can remove exactly
one.

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-10
"""

from alembic import op

revision = "0003"
down_revision = "0002"  # rule: one_head
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The row exists so checkout and credits can lock it (D13); no balance column.
    op.execute(
        """
        CREATE TABLE wallets (
            user_id text PRIMARY KEY,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    # One row per money movement. order_id has no foreign key: orders arrive with checkout.
    op.execute(
        """
        CREATE TABLE ledger_transfers (
            transfer_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            kind text NOT NULL CHECK (kind IN ('credit', 'seed', 'hold', 'release', 'refund')),
            order_id text,
            idempotency_key text,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    # The §6 entry; its ref is transfer_id. A movement is -amount on the source account
    # and +amount on the destination. amount is SGD cents.
    op.execute(
        """
        CREATE TABLE ledger_entries (
            entry_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            transfer_id bigint NOT NULL REFERENCES ledger_transfers,
            account text NOT NULL,
            amount bigint NOT NULL CHECK (amount <> 0),
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    # The escrow status (HELD, RELEASED, REFUNDED) is derived from ledger_transfers, never
    # stored. seller_id has no foreign key to sellers: this task's tests stay on money.
    op.execute(
        """
        CREATE TABLE escrow_holds (
            hold_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            order_id text NOT NULL,
            buyer_user_id text NOT NULL REFERENCES wallets,
            seller_id text NOT NULL,
            amount bigint NOT NULL CHECK (amount > 0),
            transfer_id bigint NOT NULL REFERENCES ledger_transfers,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ledger_entries_account_idx ON ledger_entries (account)")
    op.execute("CREATE INDEX ledger_entries_transfer_id_idx ON ledger_entries (transfer_id)")
    # Raises SQLSTATE P0001 (psycopg.errors.RaiseException).
    op.execute(
        """
        CREATE FUNCTION ledger_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'ledger is append-only: % on %', TG_OP, TG_TABLE_NAME;
        END;
        $$
        """
    )

    op.execute("ALTER TABLE ledger_transfers ADD CONSTRAINT ledger_transfers_idempotency_key_unique UNIQUE (idempotency_key)")  # noqa: E501  # fmt: skip  # rule: idempotency_key_unique
    op.execute("CREATE UNIQUE INDEX escrow_holds_one_per_order ON escrow_holds (order_id)")  # noqa: E501  # fmt: skip  # rule: one_hold_index
    op.execute("CREATE UNIQUE INDEX ledger_transfers_settle_once ON ledger_transfers (order_id) WHERE kind IN ('release', 'refund')")  # noqa: E501  # fmt: skip  # rule: settle_once_index
    op.execute("CREATE TRIGGER ledger_entries_append_only BEFORE UPDATE OR DELETE ON ledger_entries FOR EACH ROW EXECUTE FUNCTION ledger_append_only()")  # noqa: E501  # fmt: skip  # rule: entries_append_only
    op.execute("CREATE TRIGGER ledger_transfers_append_only BEFORE UPDATE OR DELETE ON ledger_transfers FOR EACH ROW EXECUTE FUNCTION ledger_append_only()")  # noqa: E501  # fmt: skip  # rule: transfers_append_only


def downgrade() -> None:
    raise NotImplementedError(
        "Migrations go forward only. Rebuild the database instead of downgrading."
    )
