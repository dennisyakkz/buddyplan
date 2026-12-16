import json
from datetime import UTC, date, datetime

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, false, true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow():
    return datetime.now(UTC)


class Person(Base):
    __tablename__ = "persons"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    username: Mapped[str | None] = mapped_column(String(50), unique=True, nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    profile_color: Mapped[str | None] = mapped_column(String(20), nullable=True)
    can_login: Mapped[bool] = mapped_column(Boolean, default=False)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    tasks_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # 'Bevestiging vragen voor afmelden' (REQ-BE-034)
    task_approval_required: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # REQ-BE-144: may process kept voice turns on the page 'AI trainen'
    can_train_ai: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    agenda_items: Mapped[list["AgendaItem"]] = relationship(back_populates="person", cascade="all, delete-orphan")
    calendar_feeds: Mapped[list["PersonCalendarFeed"]] = relationship(
        back_populates="person", cascade="all, delete-orphan"
    )
    tasks: Mapped[list["Task"]] = relationship(back_populates="person")

    task_managers: Mapped[list["TaskManager"]] = relationship(
        foreign_keys="TaskManager.owner_person_id",
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    manages_tasks_for: Mapped[list["TaskManager"]] = relationship(
        foreign_keys="TaskManager.manager_person_id",
        back_populates="manager",
        cascade="all, delete-orphan",
    )
    agenda_managers: Mapped[list["AgendaManager"]] = relationship(
        foreign_keys="AgendaManager.owner_person_id",
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    manages_agenda_for: Mapped[list["AgendaManager"]] = relationship(
        foreign_keys="AgendaManager.manager_person_id",
        back_populates="manager",
        cascade="all, delete-orphan",
    )
    api_tokens: Mapped[list["PersonApiToken"]] = relationship(back_populates="person", cascade="all, delete-orphan")


class PersonCalendarFeed(Base):
    __tablename__ = "person_calendar_feeds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"))
    url: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str] = mapped_column(String(100), default="")
    sync_interval_minutes: Mapped[int] = mapped_column(Integer, default=60)
    prefix: Mapped[str | None] = mapped_column(String(100), nullable=True)
    color: Mapped[str | None] = mapped_column(String(20), nullable=True)
    show_times: Mapped[bool] = mapped_column(Boolean, default=False)
    hide_title: Mapped[bool] = mapped_column(Boolean, default=False)
    # voetbal.nl feeds (REQ-BE-044..046): detected on sync; titles are shaped when shown
    is_voetbal: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    home_away_mode: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    own_team: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # REQ-BE-047, REQ-BE-048: referee duties shown as 'Fluiten <home team>' without the club
    referee_compact: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    club: Mapped[str | None] = mapped_column(String(100), nullable=True)
    etag: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_modified: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    person: Mapped["Person"] = relationship(back_populates="calendar_feeds")
    agenda_items: Mapped[list["AgendaItem"]] = relationship(back_populates="feed", cascade="all, delete-orphan")


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    person_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"), nullable=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    icon: Mapped[str] = mapped_column(String(50), default="default")
    repeat_type: Mapped[str] = mapped_column(String(20), default="daily")
    repeat_weekdays: Mapped[str] = mapped_column(Text, default="[]")
    anchor_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    day_orders: Mapped[list["TaskDayOrder"]] = relationship(back_populates="task", cascade="all, delete-orphan")
    completions: Mapped[list["TaskCompletion"]] = relationship(back_populates="task", cascade="all, delete-orphan")
    person: Mapped["Person | None"] = relationship(back_populates="tasks")

    def get_weekdays(self) -> list[int]:
        try:
            return json.loads(self.repeat_weekdays)
        except (json.JSONDecodeError, TypeError):
            return []


class TaskDayOrder(Base):
    __tablename__ = "task_day_orders"
    __table_args__ = (UniqueConstraint("task_id", "order_date", name="uq_task_day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"))
    order_date: Mapped[date] = mapped_column(Date, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    task: Mapped["Task"] = relationship(back_populates="day_orders")


class TaskCompletion(Base):
    __tablename__ = "task_completions"
    __table_args__ = (UniqueConstraint("task_id", "completion_date", name="uq_task_completion"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"))
    completion_date: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    task: Mapped["Task"] = relationship(back_populates="completions")


class TaskManager(Base):
    __tablename__ = "task_managers"
    __table_args__ = (UniqueConstraint("owner_person_id", "manager_person_id", name="uq_task_manager_pair"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"))
    manager_person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    owner: Mapped["Person"] = relationship(foreign_keys=[owner_person_id], back_populates="task_managers")
    manager: Mapped["Person"] = relationship(foreign_keys=[manager_person_id], back_populates="manages_tasks_for")


class AgendaManager(Base):
    __tablename__ = "agenda_managers"
    __table_args__ = (UniqueConstraint("owner_person_id", "manager_person_id", name="uq_agenda_manager_pair"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"))
    manager_person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    owner: Mapped["Person"] = relationship(foreign_keys=[owner_person_id], back_populates="agenda_managers")
    manager: Mapped["Person"] = relationship(foreign_keys=[manager_person_id], back_populates="manages_agenda_for")


class AgendaItem(Base):
    __tablename__ = "agenda_items"
    __table_args__ = (UniqueConstraint("feed_id", "external_uid", name="uq_feed_external_uid"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    repeat_type: Mapped[str] = mapped_column(String(20), default="daily")
    repeat_weekdays: Mapped[str] = mapped_column(Text, default="[]")
    anchor_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Last date of a multi-day imported item, which then occurs on every date up to it (REQ-BE-110)
    last_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    start_time: Mapped[str | None] = mapped_column(String(5), nullable=True)
    end_time: Mapped[str | None] = mapped_column(String(5), nullable=True)
    source: Mapped[str] = mapped_column(String(20), default="manual")
    external_uid: Mapped[str | None] = mapped_column(String(255), nullable=True)
    feed_id: Mapped[int | None] = mapped_column(
        ForeignKey("person_calendar_feeds.id", ondelete="CASCADE"), nullable=True
    )
    google_feed_id: Mapped[int | None] = mapped_column(
        ForeignKey("person_google_calendar_feeds.id", ondelete="CASCADE"), nullable=True
    )
    event_color: Mapped[str | None] = mapped_column(String(7), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    person: Mapped["Person"] = relationship(back_populates="agenda_items")
    feed: Mapped["PersonCalendarFeed | None"] = relationship(back_populates="agenda_items")
    google_feed: Mapped["PersonGoogleCalendarFeed | None"] = relationship(back_populates="agenda_items")

    def get_weekdays(self) -> list[int]:
        try:
            return json.loads(self.repeat_weekdays)
        except (json.JSONDecodeError, TypeError):
            return []


class AfvalwijzerConfig(Base):
    __tablename__ = "afvalwijzer_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    postcode: Mapped[str | None] = mapped_column(String(10), nullable=True)
    huisnummer: Mapped[str | None] = mapped_column(String(10), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    types: Mapped[list["AfvalwijzerType"]] = relationship(
        back_populates="config", cascade="all, delete-orphan", order_by="AfvalwijzerType.id"
    )


class AfvalwijzerType(Base):
    __tablename__ = "afvalwijzer_types"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    config_id: Mapped[int] = mapped_column(ForeignKey("afvalwijzer_config.id", ondelete="CASCADE"))
    waste_type: Mapped[str] = mapped_column(String(50), nullable=False)
    type_label: Mapped[str] = mapped_column(String(100), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    naam: Mapped[str] = mapped_column(String(100), default="")
    buiten_dag: Mapped[str] = mapped_column(String(20), default="day_before")
    buiten_person_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id", ondelete="SET NULL"), nullable=True)
    buiten_icon: Mapped[str] = mapped_column(String(50), default="custom:kliko-restafval")
    binnen_dag: Mapped[str] = mapped_column(String(20), default="same_day")
    binnen_person_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id", ondelete="SET NULL"), nullable=True)
    binnen_icon: Mapped[str] = mapped_column(String(50), default="custom:kliko-restafval")

    config: Mapped["AfvalwijzerConfig"] = relationship(back_populates="types")


class GoogleApiConfig(Base):
    __tablename__ = "google_api_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    client_secret: Mapped[str | None] = mapped_column(String(255), nullable=True)
    redirect_uri_override: Mapped[str | None] = mapped_column(String(512), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class PersonGoogleAuth(Base):
    __tablename__ = "person_google_auth"
    __table_args__ = (UniqueConstraint("person_id", name="uq_person_google_auth"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"))
    google_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    access_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_expiry: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    calendar_feeds: Mapped[list["PersonGoogleCalendarFeed"]] = relationship(
        back_populates="google_auth", cascade="all, delete-orphan"
    )


class PersonGoogleCalendarFeed(Base):
    __tablename__ = "person_google_calendar_feeds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"))
    auth_id: Mapped[int] = mapped_column(ForeignKey("person_google_auth.id", ondelete="CASCADE"))
    google_calendar_id: Mapped[str] = mapped_column(String(255), nullable=False)
    calendar_name: Mapped[str] = mapped_column(String(200), default="")
    calendar_color: Mapped[str | None] = mapped_column(String(20), nullable=True)
    color_filters: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    sync_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    google_auth: Mapped["PersonGoogleAuth"] = relationship(back_populates="calendar_feeds")
    agenda_items: Mapped[list["AgendaItem"]] = relationship(back_populates="google_feed", cascade="all, delete-orphan")


class PersonApiToken(Base):
    __tablename__ = "person_api_tokens"
    __table_args__ = (UniqueConstraint("person_id", "device_id", name="uq_person_api_token_device"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"))
    device_id: Mapped[str] = mapped_column(String(64), nullable=False)
    device_name: Mapped[str] = mapped_column(String(200), default="Onbekend apparaat")
    device_type: Mapped[str] = mapped_column(String(20), default="mobile")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    person: Mapped["Person"] = relationship(back_populates="api_tokens")


class DashboardUpgrade(Base):
    __tablename__ = "dashboard_upgrades"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)


class EchoUpgrade(Base):
    """An uploaded Echo Show program (REQ-BE-052); the newest row is the current one."""

    __tablename__ = "echo_upgrades"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version: Mapped[str] = mapped_column(String(20), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # Base64 Ed25519 signature made by the release build; checked by the Echo Show app (REQ-ECH-030)
    signature: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AiConfig(Base):
    """AI buddy settings (REQ-BE-081, REQ-BE-082); a single row."""

    __tablename__ = "ai_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    api_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # None means the model's own default; only sent to Gemini 3/4 models (REQ-BE-098)
    thinking_level: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # None means the default system prompt shipped with the backend
    system_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Off until an administrator switches it on (REQ-BE-081); messages sent as context (REQ-BE-087)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    context_messages: Mapped[int] = mapped_column(Integer, default=20, server_default="20")
    # Debug log with full request and response bodies (REQ-BE-092, REQ-BE-093)
    debug_log_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    debug_retention_days: Mapped[int] = mapped_column(Integer, default=7, server_default="7")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class AiMessage(Base):
    """One message of a user's conversation with the AI buddy (REQ-BE-087)."""

    __tablename__ = "ai_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)  # "user" or "assistant"
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AiPendingDeletion(Base):
    """A deletion the AI buddy proposed and the user still has to confirm (REQ-BE-086)."""

    __tablename__ = "ai_pending_deletions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # "agenda" or "task"
    item_id: Mapped[int] = mapped_column(Integer, nullable=False)
    # The user message during which the deletion was proposed; confirming needs a later message.
    proposed_in_message_id: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AiCall(Base):
    """One generateContent call to Gemini (REQ-BE-091); bodies only while debugging (REQ-BE-092)."""

    __tablename__ = "ai_calls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    # SET NULL keeps tokens and costs when a person or a conversation is deleted (REQ-BE-093)
    person_id: Mapped[int | None] = mapped_column(
        ForeignKey("persons.id", ondelete="SET NULL"), nullable=True, index=True
    )
    message_id: Mapped[int | None] = mapped_column(
        ForeignKey("ai_messages.id", ondelete="SET NULL"), nullable=True, index=True
    )
    activity: Mapped[str] = mapped_column(String(30), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)  # "ok", "empty" or "error"
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    thinking_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cached_tokens: Mapped[int] = mapped_column(Integer, default=0)
    request_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    response_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Speech calls (REQ-BE-130): milliseconds of audio heard, characters spoken
    audio_ms: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    characters: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # REQ-BE-148: the ids of the intents (voice turns) given with the call, as JSON
    intent_ids: Mapped[str | None] = mapped_column(Text, nullable=True)
    # REQ-BE-133, on the speech to text call of a voice turn: why the device was asked to wait for an answer
    # ("confirmation", "marker", "not_heard", or "none"), and whether a next turn followed on the connection
    expect_reply: Mapped[str | None] = mapped_column(String(20), nullable=True)
    replied: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class VoiceConfig(Base):
    """Voice settings (REQ-BE-121); a single row. Off until an administrator switches it on."""

    __tablename__ = "voice_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Speech to text and text to speech are chosen separately (REQ-BE-122)
    stt_provider: Mapped[str] = mapped_column(String(30), default="azure", server_default="azure")
    stt_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    stt_region: Mapped[str | None] = mapped_column(String(50), nullable=True)
    tts_provider: Mapped[str] = mapped_column(String(30), default="azure", server_default="azure")
    tts_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    tts_region: Mapped[str | None] = mapped_column(String(50), nullable=True)
    language: Mapped[str] = mapped_column(String(20), default="nl-NL", server_default="nl-NL")
    voice: Mapped[str] = mapped_column(String(100), default="nl-NL-FennaNeural", server_default="nl-NL-FennaNeural")
    # Voice data collection (REQ-BE-141)
    collect_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    consent_person_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id", ondelete="SET NULL"), nullable=True)
    consent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    retention_days: Mapped[int] = mapped_column(Integer, default=180, server_default="180")
    sample_percent: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    # 'Extra woorden' for speech to text, one per line (REQ-BE-152)
    extra_words: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class VoiceToken(Base):
    """A short-lived token that only opens the voice endpoint, for one logged-in device (REQ-BE-123)."""

    __tablename__ = "voice_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"), index=True)
    # The device it was issued to: revoking the device ends it too
    api_token_id: Mapped[int] = mapped_column(ForeignKey("person_api_tokens.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class VoiceTurn(Base):
    """A kept voice turn (REQ-BE-142, 143), processed on the page 'AI trainen' (REQ-BE-145)."""

    __tablename__ = "voice_turns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    person_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id", ondelete="SET NULL"), nullable=True)
    api_token_id: Mapped[int | None] = mapped_column(
        ForeignKey("person_api_tokens.id", ondelete="SET NULL"), nullable=True
    )
    device_name: Mapped[str] = mapped_column(String(200), default="")
    audio_file: Mapped[str | None] = mapped_column(String(100), nullable=True)  # in DATA_DIR/voice-turns
    audio_ms: Mapped[int] = mapped_column(Integer, default=0)
    transcript: Mapped[str] = mapped_column(Text, default="")
    alternatives: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON, when the service gave them
    phrases: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON: the word list given (REQ-BE-153)
    reasons: Mapped[str] = mapped_column(String(200), default="")  # comma separated; "" for a sample
    sample: Mapped[bool] = mapped_column(Boolean, default=False)
    agent_note: Mapped[str | None] = mapped_column(Text, nullable=True)  # the AI buddy's reason (not understood)
    answer: Mapped[str] = mapped_column(Text, default="")
    tool_calls: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON
    intent_ids: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)  # open, processed, wrong_call
    corrected_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    meaning: Mapped[str | None] = mapped_column(Text, nullable=True)
    processed_by: Mapped[int | None] = mapped_column(ForeignKey("persons.id", ondelete="SET NULL"), nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)


class AiModelPrice(Base):
    """Price of a Gemini model in US dollars per 1M tokens, valid from a date (REQ-BE-095)."""

    __tablename__ = "ai_model_prices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    model: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    input_price_per_1m: Mapped[float] = mapped_column(Float, nullable=False)
    output_price_per_1m: Mapped[float] = mapped_column(Float, nullable=False)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TaskApproval(Base):
    """A task occurrence reported as done that needs approval (REQ-BE-035, REQ-BE-036).

    One row per occurrence: 'waiting' until an approver decides; the decision stays for the
    'al bevestigd door …' message, and a new report after a rejection makes it wait again.
    """

    __tablename__ = "task_approvals"
    __table_args__ = (UniqueConstraint("task_id", "completion_date", name="uq_task_approval"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    completion_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(10), default="waiting", index=True)  # waiting | approved | rejected
    reported_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    # None when reported by a wall tablet
    reported_by_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id", ondelete="SET NULL"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # None for an automatic completion (REQ-BE-037)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class PushDevice(Base):
    """The Firebase token of a logged-in mobile app (REQ-BE-101)."""

    __tablename__ = "push_devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    api_token_id: Mapped[int] = mapped_column(
        ForeignKey("person_api_tokens.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"), index=True)
    fcm_token: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class PushConfig(Base):
    """Firebase settings from the 'Meldingen' page (REQ-BE-100, REQ-BE-106); a single row."""

    __tablename__ = "push_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    service_account_json: Mapped[str] = mapped_column(Text, nullable=False)
    google_services_json: Mapped[str] = mapped_column(Text, nullable=False)
    project_id: Mapped[str] = mapped_column(String(200), nullable=False)
    client_email: Mapped[str] = mapped_column(String(320), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class SshKey(Base):
    """An SSH public key that opens the Echo Shows on which SSH is switched on (REQ-BE-160, REQ-BE-161)."""

    __tablename__ = "ssh_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    key_type: Mapped[str] = mapped_column(String(60), nullable=False)
    key_data: Mapped[str] = mapped_column(Text, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class EchoDevice(Base):
    """An Echo Show that has asked for its access setting, with its own SSH switch (REQ-BE-160, REQ-BE-162)."""

    __tablename__ = "echo_devices"

    device_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    ssh_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    can_apply: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
