"""Extra words for speech to text, and the word list given with a kept voice turn (REQ-BE-151 .. 153)."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "015_speech_word_list"
down_revision: str | None = "014_voice_data"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = {"voice_config": "extra_words", "voice_turns": "phrases"}


def upgrade() -> None:
    # 001 builds the schema from the current models, so fresh databases already have these columns
    inspector = sa.inspect(op.get_bind())
    for table, column in COLUMNS.items():
        if column not in {col["name"] for col in inspector.get_columns(table)}:
            with op.batch_alter_table(table) as batch_op:
                batch_op.add_column(sa.Column(column, sa.Text(), nullable=True))


def downgrade() -> None:
    for table, column in COLUMNS.items():
        with op.batch_alter_table(table) as batch_op:
            batch_op.drop_column(column)
