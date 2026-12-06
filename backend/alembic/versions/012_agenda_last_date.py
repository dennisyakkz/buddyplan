"""Add AgendaItem.last_date for multi-day imported items, and sync every Google feed in full once (REQ-BE-110)."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "012_agenda_last_date"
down_revision: str | None = "011_echo_upgrades"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    conn = op.get_bind()
    # 001 builds the schema from the current models, so fresh databases already have this column
    columns = {col["name"] for col in sa.inspect(conn).get_columns("agenda_items")}
    if "last_date" not in columns:
        with op.batch_alter_table("agenda_items") as batch_op:
            batch_op.add_column(sa.Column("last_date", sa.Date(), nullable=True))

    # Google feeds sync incrementally, so items imported before this change would never get their
    # last date. Without a sync token the next sync is a full one.
    if sa.inspect(conn).has_table("person_google_calendar_feeds"):
        conn.execute(sa.text("UPDATE person_google_calendar_feeds SET sync_token = NULL"))


def downgrade() -> None:
    with op.batch_alter_table("agenda_items") as batch_op:
        batch_op.drop_column("last_date")
