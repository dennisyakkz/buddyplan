"""Voice data collection: settings, the right to train the AI, kept voice turns and the intents given (REQ-BE-140 .. 148)."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "014_voice_data"
down_revision: str | None = "013_voice"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VOICE_CONFIG_COLUMNS = [
    sa.Column("collect_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    sa.Column("consent_person_id", sa.Integer(), nullable=True),
    sa.Column("consent_at", sa.DateTime(), nullable=True),
    sa.Column("retention_days", sa.Integer(), nullable=False, server_default="180"),
    sa.Column("sample_percent", sa.Integer(), nullable=False, server_default="5"),
]


def _add_missing(inspector, table: str, columns: list[sa.Column]) -> None:
    present = {col["name"] for col in inspector.get_columns(table)}
    missing = [col for col in columns if col.name not in present]
    if missing:
        with op.batch_alter_table(table) as batch_op:
            for col in missing:
                batch_op.add_column(col)


def upgrade() -> None:
    # 001 builds the schema from the current models, so fresh databases already have all of this
    inspector = sa.inspect(op.get_bind())
    _add_missing(inspector, "voice_config", VOICE_CONFIG_COLUMNS)
    _add_missing(
        inspector, "persons", [sa.Column("can_train_ai", sa.Boolean(), nullable=False, server_default=sa.false())]
    )
    _add_missing(inspector, "ai_calls", [sa.Column("intent_ids", sa.Text(), nullable=True)])
    if not inspector.has_table("voice_turns"):
        op.create_table(
            "voice_turns",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("person_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="SET NULL"), nullable=True),
            sa.Column(
                "api_token_id",
                sa.Integer(),
                sa.ForeignKey("person_api_tokens.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("device_name", sa.String(200), nullable=False, server_default=""),
            sa.Column("audio_file", sa.String(100), nullable=True),
            sa.Column("audio_ms", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("transcript", sa.Text(), nullable=False, server_default=""),
            sa.Column("alternatives", sa.Text(), nullable=True),
            sa.Column("reasons", sa.String(200), nullable=False, server_default=""),
            sa.Column("sample", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("agent_note", sa.Text(), nullable=True),
            sa.Column("answer", sa.Text(), nullable=False, server_default=""),
            sa.Column("tool_calls", sa.Text(), nullable=True),
            sa.Column("intent_ids", sa.Text(), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="open"),
            sa.Column("corrected_text", sa.Text(), nullable=True),
            sa.Column("meaning", sa.Text(), nullable=True),
            sa.Column("processed_by", sa.Integer(), sa.ForeignKey("persons.id", ondelete="SET NULL"), nullable=True),
            sa.Column("processed_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_voice_turns_created_at", "voice_turns", ["created_at"])
        op.create_index("ix_voice_turns_status", "voice_turns", ["status"])
        op.create_index("ix_voice_turns_processed_at", "voice_turns", ["processed_at"])


def downgrade() -> None:
    op.drop_table("voice_turns")
    with op.batch_alter_table("ai_calls") as batch_op:
        batch_op.drop_column("intent_ids")
    with op.batch_alter_table("persons") as batch_op:
        batch_op.drop_column("can_train_ai")
    with op.batch_alter_table("voice_config") as batch_op:
        for col in reversed(VOICE_CONFIG_COLUMNS):
            batch_op.drop_column(col.name)
