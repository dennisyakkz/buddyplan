"""Task guidance: steps, templates, moments, routines, runs, support profiles, duty roster and announcements (REQ-BE-170 .. 188)."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "018_task_guidance"
down_revision: str | None = "017_device_access"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

C = sa.Column


def _tables() -> list[tuple[str, list]]:
    return [
        (
            "routines",
            [
                C("id", sa.Integer(), primary_key=True, autoincrement=True),
                C("person_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="CASCADE"), index=True),
                C("name", sa.String(100), nullable=False),
                C("moment_kind", sa.String(20), nullable=False, server_default="today"),
                C("moment_time", sa.String(5), nullable=True),
                C("moment_end", sa.String(5), nullable=True),
                C("moment_task_id", sa.Integer(), sa.ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True),
                C(
                    "moment_agenda_item_id",
                    sa.Integer(),
                    sa.ForeignKey("agenda_items.id", ondelete="SET NULL"),
                    nullable=True,
                ),
                C("moment_minutes", sa.Integer(), nullable=True),
                C("created_at", sa.DateTime(), nullable=True),
            ],
        ),
        (
            "task_steps",
            [
                C("id", sa.Integer(), primary_key=True, autoincrement=True),
                C("task_id", sa.Integer(), sa.ForeignKey("tasks.id", ondelete="CASCADE"), index=True),
                C("position", sa.Integer(), nullable=True),
                C("text", sa.String(120), nullable=False),
                C("icon", sa.String(50), nullable=True),
                C("photo", sa.String(80), nullable=True),
                C("timer_seconds", sa.Integer(), nullable=True),
            ],
        ),
        (
            "step_templates",
            [
                C("id", sa.Integer(), primary_key=True, autoincrement=True),
                C("name", sa.String(100), nullable=False, unique=True),
                C("builtin", sa.Boolean(), nullable=False, server_default=sa.false()),
                C("created_by_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="SET NULL"), nullable=True),
                C("steps_json", sa.Text(), nullable=True),
                C("created_at", sa.DateTime(), nullable=True),
            ],
        ),
        (
            "task_runs",
            [
                C("id", sa.Integer(), primary_key=True, autoincrement=True),
                C("task_id", sa.Integer(), sa.ForeignKey("tasks.id", ondelete="CASCADE"), index=True),
                C("run_date", sa.Date(), nullable=False, index=True),
                C("started_at", sa.DateTime(), nullable=True),
                C("done_at", sa.DateTime(), nullable=True),
                C("current_step", sa.Integer(), nullable=True),
                C("step_started_at", sa.DateTime(), nullable=True),
                C("last_action_at", sa.DateTime(), nullable=True),
                C("paused", sa.Boolean(), nullable=True),
                C("skipped", sa.Boolean(), nullable=True),
                C("picked_at", sa.DateTime(), nullable=True),
                C("later_count", sa.Integer(), nullable=True),
                C("not_before", sa.DateTime(), nullable=True),
                C("now_since", sa.DateTime(), nullable=True),
                C("chain_step", sa.Integer(), nullable=True),
                C("chain_hurry", sa.Boolean(), nullable=True),
                C("asking", sa.Boolean(), nullable=True),
                C("cant", sa.String(20), nullable=True),
                C("cant_at", sa.DateTime(), nullable=True),
                C("helper_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="SET NULL"), nullable=True),
                sa.UniqueConstraint("task_id", "run_date", name="uq_task_run"),
            ],
        ),
        (
            "person_guidance",
            [
                C("person_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="CASCADE"), primary_key=True),
                C("profile", sa.String(20), nullable=True),
                C("now_display", sa.String(10), nullable=True),
                C("now_auto", sa.Boolean(), nullable=True),
                C("chooser", sa.String(10), nullable=True),
                C("show_next", sa.Boolean(), nullable=True),
                C("chain_minutes", sa.String(30), nullable=True),
                C("later_times", sa.Integer(), nullable=True),
                C("later_minutes", sa.Integer(), nullable=True),
                C("step_mode", sa.String(10), nullable=True),
                C("tone", sa.String(10), nullable=True),
                C("rest_start", sa.String(5), nullable=True),
                C("rest_end", sa.String(5), nullable=True),
                C("channel_dashboard", sa.Boolean(), nullable=True),
                C("channel_phone", sa.Boolean(), nullable=True),
                C("channel_echo", sa.Boolean(), nullable=True),
                C("receivers", sa.String(10), nullable=True),
                C("last_receiver_id", sa.Integer(), nullable=True),
                C("signal", sa.Integer(), nullable=True),
            ],
        ),
        (
            "duty_blocks",
            [
                C("id", sa.Integer(), primary_key=True, autoincrement=True),
                C("person_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="CASCADE"), index=True),
                C("weekday", sa.Integer(), nullable=False),
                C("start_time", sa.String(5), nullable=False),
                C("end_time", sa.String(5), nullable=False),
                C("caregiver_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="CASCADE")),
            ],
        ),
        (
            "guidance_config",
            [
                C("id", sa.Integer(), primary_key=True, autoincrement=True),
                C("spread", sa.String(15), nullable=True),
                C("wait_minutes", sa.Integer(), nullable=True),
            ],
        ),
        (
            "caregiver_alerts",
            [
                C("id", sa.Integer(), primary_key=True, autoincrement=True),
                C("run_id", sa.Integer(), sa.ForeignKey("task_runs.id", ondelete="CASCADE"), index=True),
                C("kind", sa.String(10), nullable=False),
                C("receivers_json", sa.Text(), nullable=True),
                C("turn", sa.Integer(), nullable=True),
                C("to_all", sa.Boolean(), nullable=True),
                C("turn_at", sa.DateTime(), nullable=True),
                C("opened", sa.Boolean(), nullable=True),
                C("answer", sa.String(10), nullable=True),
                C("answered_by_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="SET NULL"), nullable=True),
                C("answered_at", sa.DateTime(), nullable=True),
                C("created_at", sa.DateTime(), nullable=True),
            ],
        ),
        (
            "announcements",
            [
                C("id", sa.Integer(), primary_key=True, autoincrement=True),
                C("run_id", sa.Integer(), sa.ForeignKey("task_runs.id", ondelete="CASCADE"), index=True),
                C("person_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="CASCADE"), index=True),
                C("kind", sa.String(10), nullable=False),
                C("text", sa.String(300), nullable=False),
                C("priority", sa.String(10), nullable=True),
                C("created_at", sa.DateTime(), nullable=False),
                C("expires_at", sa.DateTime(), nullable=False),
                C("chain_step", sa.Integer(), nullable=True),
            ],
        ),
        (
            "announcement_results",
            [
                C("id", sa.Integer(), primary_key=True, autoincrement=True),
                C(
                    "announcement_id",
                    sa.Integer(),
                    sa.ForeignKey("announcements.id", ondelete="CASCADE"),
                    index=True,
                ),
                C("device_id", sa.String(64), nullable=False),
                C("status", sa.String(10), nullable=True),
                C("reason", sa.String(30), nullable=True),
                sa.UniqueConstraint("announcement_id", "device_id", name="uq_announcement_device"),
            ],
        ),
    ]


def _task_columns() -> list:
    return [
        C("step_mode", sa.String(10), nullable=True),
        C("moment_kind", sa.String(20), nullable=False, server_default="today"),
        C("moment_time", sa.String(5), nullable=True),
        C("moment_end", sa.String(5), nullable=True),
        C("moment_task_id", sa.Integer(), nullable=True),
        C("moment_agenda_item_id", sa.Integer(), nullable=True),
        C("moment_minutes", sa.Integer(), nullable=True),
        C("duration_estimate", sa.Integer(), nullable=False, server_default="5"),
        C("duration_pinned", sa.Boolean(), nullable=False, server_default=sa.false()),
        C("missed", sa.String(10), nullable=False, server_default="catch_up"),
        C("followup_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        C("followup_minutes", sa.String(30), nullable=True),
        C("quiet_hours", sa.Boolean(), nullable=False, server_default=sa.false()),
        C("routine_id", sa.Integer(), nullable=True),
        C("routine_position", sa.Integer(), nullable=False, server_default="0"),
    ]


_TASK_FKS = {
    "moment_task_id": ("fk_tasks_moment_task", "tasks"),
    "moment_agenda_item_id": ("fk_tasks_moment_agenda_item", "agenda_items"),
    "routine_id": ("fk_tasks_routine", "routines"),
}


def upgrade() -> None:
    # 001 builds the schema from the current models, so on a fresh database all of this exists already
    inspector = sa.inspect(op.get_bind())
    for name, columns in _tables():
        if not inspector.has_table(name):
            op.create_table(name, *columns)
    existing = {c["name"] for c in inspector.get_columns("tasks")}
    missing = [c for c in _task_columns() if c.name not in existing]
    if missing:
        with op.batch_alter_table("tasks") as batch_op:
            for column in missing:
                batch_op.add_column(column)
            for column in missing:
                if column.name in _TASK_FKS:
                    fk_name, target = _TASK_FKS[column.name]
                    batch_op.create_foreign_key(fk_name, target, [column.name], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    # Batch mode rebuilds the table, so foreign keys on the dropped columns go with them
    with op.batch_alter_table("tasks") as batch_op:
        for column in reversed(_task_columns()):
            batch_op.drop_column(column.name)
    for name, _columns in reversed(_tables()):
        op.drop_table(name)
