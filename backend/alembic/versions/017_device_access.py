"""SSH keys shared by the Echo Shows and a per-device SSH switch (REQ-BE-160 .. 162)."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "017_device_access"
down_revision: str | None = "016_voice_expect_reply"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 001 builds the schema from the current models, so fresh databases already have these tables
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("ssh_keys"):
        op.create_table(
            "ssh_keys",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("name", sa.String(50), nullable=False, unique=True),
            sa.Column("key_type", sa.String(60), nullable=False),
            sa.Column("key_data", sa.Text(), nullable=False),
            sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
        )
    if not inspector.has_table("echo_devices"):
        op.create_table(
            "echo_devices",
            sa.Column("device_id", sa.String(64), primary_key=True),
            sa.Column("ssh_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("can_apply", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        )


def downgrade() -> None:
    op.drop_table("echo_devices")
    op.drop_table("ssh_keys")
