"""Passkeys: the demo users, their passkey credentials and pending registration challenges
(D27, contracts §5, §8)

`users` is seeded with the frontend's three demo users. `credential_id` is the base64url
text, unique across all users; `public_key` is the COSE key bytes as the authenticator sent
them. A credential is never deleted (contracts §8). `passkey_challenges` holds at most one
pending registration challenge per user. A unique index on `passkey_credentials.user_id`
refuses a second passkey per user, however two enrolments overlap. `mandates.user_id` gets
no foreign key: existing mandates tests create mandates for users that are not seeded.

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-17
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

_ONE_PASSKEY_PER_USER = (
    "CREATE UNIQUE INDEX passkey_credentials_user_id_idx ON passkey_credentials (user_id)"
)


def upgrade() -> None:
    op.execute("CREATE TABLE users (user_id text PRIMARY KEY, name text NOT NULL)")
    op.execute(
        "INSERT INTO users (user_id, name) VALUES"
        " ('usr_01', 'Alex'), ('usr_02', 'Sam'), ('usr_03', 'Jamie')"
    )
    op.execute(
        """
        CREATE TABLE passkey_credentials (
            credential_id text PRIMARY KEY,
            user_id text NOT NULL REFERENCES users,
            public_key bytea NOT NULL,
            sign_count bigint NOT NULL CHECK (sign_count >= 0),
            transports jsonb,
            created_at timestamptz NOT NULL
        )
        """
    )
    op.execute(_ONE_PASSKEY_PER_USER)  # rule: one_passkey_per_user
    op.execute(
        """
        CREATE TABLE passkey_challenges (
            user_id text PRIMARY KEY REFERENCES users,
            challenge bytea NOT NULL,
            created_at timestamptz NOT NULL
        )
        """
    )


def downgrade() -> None:
    raise NotImplementedError(
        "Migrations go forward only. Rebuild the database instead of downgrading."
    )
