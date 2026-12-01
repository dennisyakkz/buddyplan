"""Task completion approval and push notifications (REQ-BE-034..037, REQ-BE-100..107)."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "010_task_approval_and_push"
down_revision: str | None = "009_ai_thinking_level"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 001 builds the schema from the current models, so fresh databases already have all of this
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())

    columns = {c["name"] for c in inspector.get_columns("persons")}
    if "task_approval_required" not in columns:
        with op.batch_alter_table("persons") as batch_op:
            batch_op.add_column(
                sa.Column("task_approval_required", sa.Boolean(), nullable=False, server_default=sa.false())
            )

    if "task_approvals" not in tables:
        op.create_table(
            "task_approvals",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("task_id", sa.Integer(), sa.ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False),
            sa.Column("completion_date", sa.Date(), nullable=False),
            sa.Column("status", sa.String(10), nullable=False),
            sa.Column("reported_at", sa.DateTime(), nullable=False),
            sa.Column("reported_by_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="SET NULL")),
            sa.Column("decided_at", sa.DateTime()),
            sa.Column("decided_by_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="SET NULL")),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("task_id", "completion_date", name="uq_task_approval"),
        )
        op.create_index("ix_task_approvals_task_id", "task_approvals", ["task_id"])
        op.create_index("ix_task_approvals_status", "task_approvals", ["status"])

    if "push_devices" not in tables:
        op.create_table(
            "push_devices",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "api_token_id",
                sa.Integer(),
                sa.ForeignKey("person_api_tokens.id", ondelete="CASCADE"),
                nullable=False,
                unique=True,
            ),
            sa.Column("person_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="CASCADE"), nullable=False),
            sa.Column("fcm_token", sa.Text(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_push_devices_person_id", "push_devices", ["person_id"])

    if "push_config" not in tables:
        op.create_table(
            "push_config",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("service_account_json", sa.Text(), nullable=False),
            sa.Column("google_services_json", sa.Text(), nullable=False),
            sa.Column("project_id", sa.String(200), nullable=False),
            sa.Column("client_email", sa.String(320), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
        )


def downgrade() -> None:
    op.drop_table("push_config")
    op.drop_table("push_devices")
    op.drop_table("task_approvals")
    with op.batch_alter_table("persons") as batch_op:
        batch_op.drop_column("task_approval_required")
