"""Checkout: carts, approval records, orders and idempotency keys (D4, D13, D23, D38, D39)

`carts` keeps every cart the check stored for a mandate, newest `cart_seq` last; `verdict`
is null until the cart is checked. `approvals` is the passkey approval record of a confirm
cart, written only by `/approve-cart`. `orders` holds the order as at checkout, its items
copied so the view never changes with the catalog; one order per mandate, by a unique
constraint of its own. `idempotency_keys` keeps the first successful response of an
`Idempotency-Key`, scoped to the caller.

Revision ID: 0007
Revises: 0006
Create Date: 2026-10-19
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE carts (
            cart_seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            intent_id text NOT NULL REFERENCES mandates,
            cart jsonb NOT NULL,
            cart_hash text NOT NULL,
            verdict jsonb,
            created_at timestamptz NOT NULL
        )
        """
    )
    op.execute("CREATE INDEX carts_intent_seq ON carts (intent_id, cart_seq)")
    op.execute(
        """
        CREATE TABLE approvals (
            intent_id text REFERENCES mandates,
            cart_hash text,
            credential_id text NOT NULL,
            assertion jsonb NOT NULL,
            approved_at timestamptz NOT NULL,
            PRIMARY KEY (intent_id, cart_hash)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE orders (
            order_id text PRIMARY KEY,
            intent_id text NOT NULL REFERENCES mandates,
            cart_hash text NOT NULL,
            amount bigint NOT NULL,
            seller_id text NOT NULL,
            items jsonb NOT NULL,
            shipped_at timestamptz,
            delivered_at timestamptz,
            created_at timestamptz NOT NULL
        )
        """
    )
    op.execute("ALTER TABLE orders ADD CONSTRAINT orders_one_per_mandate UNIQUE (intent_id)")  # noqa: E501  # fmt: skip  # rule: one_order_per_mandate
    op.execute(
        """
        CREATE TABLE idempotency_keys (
            user_id text,
            idempotency_key text,
            request_hash text NOT NULL,
            response jsonb NOT NULL,
            created_at timestamptz NOT NULL,
            PRIMARY KEY (user_id, idempotency_key)
        )
        """
    )


def downgrade() -> None:
    raise NotImplementedError(
        "Migrations go forward only. Rebuild the database instead of downgrading."
    )
