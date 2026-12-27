"""Person roles and shopping lists: persons.role, tasks.created_by_id/shopping_list_id and the shopping tables (REQ-BE-025, REQ-BE-190 .. 197)."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "019_roles_shopping"
down_revision: str | None = "018_task_guidance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

C = sa.Column


def _tables() -> list[tuple[str, list]]:
    return [
        (
            "shopping_photos",
            [
                C("id", sa.Integer(), primary_key=True, autoincrement=True),
                C("store", sa.String(20), nullable=False, index=True),
                C("file", sa.String(80), nullable=False, unique=True),
                C("sha256", sa.String(64), nullable=False, index=True),
                C("source_url", sa.Text(), nullable=True),
                C("size_bytes", sa.Integer(), nullable=True),
                C("created_at", sa.DateTime(), nullable=True),
                C("unused_since", sa.DateTime(), nullable=True),
            ],
        ),
        (
            "shopping_lists",
            [
                C("id", sa.Integer(), primary_key=True, autoincrement=True),
                C("name", sa.String(60), nullable=False),
                C("store", sa.String(20), nullable=False),
                C("favourite", sa.Boolean(), nullable=False, server_default=sa.false()),
                C("created_by_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="SET NULL"), nullable=True),
                C("created_at", sa.DateTime(), nullable=True),
                C("updated_at", sa.DateTime(), nullable=True),
                sa.UniqueConstraint("store", "name", name="uq_shopping_list_store_name"),
            ],
        ),
        (
            "shopping_items",
            [
                C("id", sa.Integer(), primary_key=True, autoincrement=True),
                C("list_id", sa.Integer(), sa.ForeignKey("shopping_lists.id", ondelete="CASCADE"), index=True),
                C("position", sa.Integer(), nullable=True),
                C("name", sa.String(80), nullable=False),
                C("quantity", sa.Integer(), nullable=True),
                C("note", sa.String(120), nullable=True),
                C("photo_id", sa.Integer(), sa.ForeignKey("shopping_photos.id", ondelete="SET NULL"), nullable=True),
                C("updated_at", sa.DateTime(), nullable=True),
            ],
        ),
        (
            "shopping_marks",
            [
                C("id", sa.Integer(), primary_key=True, autoincrement=True),
                C("task_id", sa.Integer(), sa.ForeignKey("tasks.id", ondelete="CASCADE"), index=True),
                C("item_id", sa.Integer(), sa.ForeignKey("shopping_items.id", ondelete="CASCADE"), index=True),
                C("mark_date", sa.Date(), nullable=False),
                C("state", sa.String(10), nullable=False),
                C("marked_by_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="SET NULL"), nullable=True),
                C("marked_at", sa.DateTime(), nullable=True),
                sa.UniqueConstraint("task_id", "item_id", "mark_date", name="uq_shopping_mark"),
            ],
        ),
    ]


_TASK_FKS = {
    "created_by_id": ("fk_tasks_created_by_id", "persons"),
    "shopping_list_id": ("fk_tasks_shopping_list_id", "shopping_lists"),
}


def _task_columns() -> list[sa.Column]:
    return [C("created_by_id", sa.Integer(), nullable=True), C("shopping_list_id", sa.Integer(), nullable=True)]


def _backfill_roles(bind) -> None:
    """REQ-BE-025: whoever manages another person's tasks is a caregiver; whoever has tasks and
    another task manager is supported; everyone else other. A caregiver wins over supported."""
    pairs = bind.execute(
        sa.text(
            "SELECT owner_person_id, manager_person_id FROM task_managers WHERE owner_person_id != manager_person_id"
        )
    ).fetchall()
    managers = {m for _o, m in pairs}
    enabled = {r[0] for r in bind.execute(sa.text("SELECT id FROM persons WHERE tasks_enabled = 1")).fetchall()}
    supported = {o for o, _m in pairs if o in enabled} - managers
    for pid in managers:
        bind.execute(sa.text("UPDATE persons SET role = 'caregiver' WHERE id = :id"), {"id": pid})
    for pid in supported:
        bind.execute(sa.text("UPDATE persons SET role = 'supported' WHERE id = :id"), {"id": pid})


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    # 001 builds the schema from the current models, so on a fresh database all of this exists already
    for name, columns in _tables():
        if not inspector.has_table(name):
            op.create_table(name, *columns)

    person_columns = {c["name"] for c in inspector.get_columns("persons")}
    if "role" not in person_columns:
        with op.batch_alter_table("persons") as batch_op:
            batch_op.add_column(C("role", sa.String(20), nullable=False, server_default="other"))
        _backfill_roles(bind)

    existing = {c["name"] for c in inspector.get_columns("tasks")}
    missing = [c for c in _task_columns() if c.name not in existing]
    if missing:
        with op.batch_alter_table("tasks") as batch_op:
            for column in missing:
                batch_op.add_column(column)
            for column in missing:
                fk_name, target = _TASK_FKS[column.name]
                batch_op.create_foreign_key(fk_name, target, [column.name], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    with op.batch_alter_table("tasks") as batch_op:
        for column in reversed(_task_columns()):
            batch_op.drop_column(column.name)
    with op.batch_alter_table("persons") as batch_op:
        batch_op.drop_column("role")
    for name, _columns in reversed(_tables()):
        op.drop_table(name)
