"""Uploaded Echo Show programs, with their version, size, SHA-256 and signature (REQ-BE-052)."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "011_echo_upgrades"
down_revision: str | None = "010_task_approval_and_push"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 001 builds the schema from the current models, so fresh databases already have this table
    if sa.inspect(op.get_bind()).has_table("echo_upgrades"):
        return
    op.create_table(
        "echo_upgrades",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("version", sa.String(20), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("signature", sa.Text(), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("echo_upgrades"):
        op.drop_table("echo_upgrades")
