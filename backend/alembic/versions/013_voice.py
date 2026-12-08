"""Voice settings and voice tokens, and the length of speech calls in the AI call log (REQ-BE-121, 123, 130)."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "013_voice"
down_revision: str | None = "012_agenda_last_date"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 001 builds the schema from the current models, so fresh databases already have all of this
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("voice_config"):
        op.create_table(
            "voice_config",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("stt_provider", sa.String(30), nullable=False, server_default="azure"),
            sa.Column("stt_key", sa.String(255), nullable=True),
            sa.Column("stt_region", sa.String(50), nullable=True),
            sa.Column("tts_provider", sa.String(30), nullable=False, server_default="azure"),
            sa.Column("tts_key", sa.String(255), nullable=True),
            sa.Column("tts_region", sa.String(50), nullable=True),
            sa.Column("language", sa.String(20), nullable=False, server_default="nl-NL"),
            sa.Column("voice", sa.String(100), nullable=False, server_default="nl-NL-FennaNeural"),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
        )
    if not inspector.has_table("voice_tokens"):
        op.create_table(
            "voice_tokens",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("person_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="CASCADE"), nullable=False),
            sa.Column(
                "api_token_id",
                sa.Integer(),
                sa.ForeignKey("person_api_tokens.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
            sa.Column("expires_at", sa.DateTime(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_voice_tokens_person_id", "voice_tokens", ["person_id"])
        op.create_index("ix_voice_tokens_api_token_id", "voice_tokens", ["api_token_id"])
    columns = {col["name"] for col in inspector.get_columns("ai_calls")}
    missing = [name for name in ("audio_ms", "characters") if name not in columns]
    if missing:
        with op.batch_alter_table("ai_calls") as batch_op:
            for name in missing:
                batch_op.add_column(sa.Column(name, sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("ai_calls") as batch_op:
        batch_op.drop_column("characters")
        batch_op.drop_column("audio_ms")
    op.drop_table("voice_tokens")
    op.drop_table("voice_config")
