"""Whether a voice turn asked the device to wait for an answer, and whether one followed (REQ-BE-133)."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "016_voice_expect_reply"
down_revision: str | None = "015_speech_word_list"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = {"expect_reply": sa.String(20), "replied": sa.Boolean()}


def upgrade() -> None:
    # 001 builds the schema from the current models, so fresh databases already have these columns
    existing = {col["name"] for col in sa.inspect(op.get_bind()).get_columns("ai_calls")}
    missing = [name for name in COLUMNS if name not in existing]
    if missing:
        with op.batch_alter_table("ai_calls") as batch_op:
            for name in missing:
                batch_op.add_column(sa.Column(name, COLUMNS[name], nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("ai_calls") as batch_op:
        for name in COLUMNS:
            batch_op.drop_column(name)
