"""Voice data (REQ-BE-140 .. 148): kept voice turns, processing them, and the intents made from them."""

import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from app.database import DATA_DIR
from app.models import Person, PersonApiToken, VoiceConfig, VoiceTurn
from app.services.voice import speech

logger = logging.getLogger(__name__)

AUDIO_DIR_NAME = "voice-turns"

# Why a turn was kept (REQ-BE-142)
NOTHING_HEARD = "nothing_heard"
FAILED = "failed"
NOT_UNDERSTOOD = "not_understood"
REPEATED = "repeated"
STOPPED = "stopped"
REASON_LABELS = {
    NOTHING_HEARD: "Niets verstaan",
    FAILED: "Mislukt",
    NOT_UNDERSTOOD: "Niet begrepen",
    REPEATED: "Herhaald",
    STOPPED: "Afgebroken",
}

# Statuses of a kept turn (REQ-BE-145)
OPEN = "open"
PROCESSED = "processed"
WRONG_CALL = "wrong_call"
DELETE_REASONS = {"wrong_call": "Foutieve aanroep", "not_relevant": "Niet relevant"}

MAX_INTENTS = 50  # REQ-BE-148
DEFAULT_RETENTION_DAYS = 180
DEFAULT_SAMPLE_PERCENT = 5

INTENTS_HEADER = (
    "Voorbeelden van wat gebruikers eerder bedoelden. De spraakherkenning maakt soms fouten, en sommige "
    "gebruikers spreken of formuleren anders. Gebruik een voorbeeld als het bericht erop lijkt; past het niet, "
    "negeer het dan. De regels hierboven gaan voor."
)


def audio_dir() -> Path:
    return DATA_DIR / AUDIO_DIR_NAME


def _now() -> datetime:
    """Naive UTC, as the database stores it."""
    return datetime.now(UTC).replace(tzinfo=None)


# --- settings (REQ-BE-141) ------------------------------------------------------------------------


def collecting(cfg: VoiceConfig | None) -> bool:
    return bool(cfg and cfg.collect_enabled)


def settings_to_dict(db: Session, cfg: VoiceConfig | None) -> dict:
    consent_by = db.get(Person, cfg.consent_person_id) if cfg and cfg.consent_person_id else None
    return {
        "collect_enabled": collecting(cfg),
        "consent_by": consent_by.name if consent_by else None,
        "consent_at": cfg.consent_at.replace(tzinfo=UTC).isoformat() if cfg and cfg.consent_at else None,
        "retention_days": (cfg.retention_days if cfg else None) or DEFAULT_RETENTION_DAYS,
        "sample_percent": cfg.sample_percent if cfg and cfg.sample_percent is not None else DEFAULT_SAMPLE_PERCENT,
        "kept_turns": db.query(VoiceTurn).count(),
    }


def apply_settings(
    cfg: VoiceConfig,
    admin: Person,
    *,
    collect_enabled: bool | None,
    consent: bool,
    retention_days: int | None,
    sample_percent: int | None,
) -> None:
    """Raises ValueError with a Dutch message for a value out of range or missing consent."""
    if retention_days is not None and not 1 <= retention_days <= 3650:
        raise ValueError("De bewaartermijn is 1 tot 3650 dagen")
    if sample_percent is not None and not 0 <= sample_percent <= 100:
        raise ValueError("Het deel gewone beurten is 0 tot 100 procent")
    if collect_enabled and not cfg.collect_enabled:
        if not consent:
            raise ValueError("Geef eerst toestemming om spraakdata te verzamelen")
        cfg.consent_person_id, cfg.consent_at = admin.id, _now()
    if collect_enabled is not None:
        cfg.collect_enabled = collect_enabled
    if retention_days is not None:
        cfg.retention_days = retention_days
    if sample_percent is not None:
        cfg.sample_percent = sample_percent


# --- a turn being recorded (REQ-BE-142, 143) ------------------------------------------------------


@dataclass
class TurnRecord:
    """What the voice session gathers about one turn, kept only when it has a reason or is sampled."""

    audio: bytes
    started: datetime = field(default_factory=_now)
    transcript: str = ""
    reasons: list[str] = field(default_factory=list)
    agent_note: str | None = None
    answer: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    intent_ids: list[int] = field(default_factory=list)
    alternatives: list[dict] = field(default_factory=list)  # REQ-BE-153
    phrases: list[str] = field(default_factory=list)
    ended: datetime | None = None
    saved_id: int | None = None

    def add(self, reason: str) -> None:
        if reason not in self.reasons:
            self.reasons.append(reason)


def save_turn(db: Session, rec: TurnRecord, *, person_id: int, api_token_id: int | None, sample: bool) -> int:
    """Stores the turn and its audio (as a WAV file in the data directory); returns its id."""
    folder = audio_dir()
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.wav"
    (folder / name).write_bytes(speech.wav(rec.audio, speech.SAMPLE_RATE))
    device = db.get(PersonApiToken, api_token_id) if api_token_id else None
    turn = VoiceTurn(
        created_at=rec.started,
        person_id=person_id,
        api_token_id=device.id if device else None,
        device_name=(device.device_name if device else "") or "",
        audio_file=name,
        audio_ms=speech.audio_ms(rec.audio),
        transcript=rec.transcript,
        reasons=",".join(rec.reasons),
        sample=sample,
        agent_note=rec.agent_note,
        answer=rec.answer,
        tool_calls=json.dumps(rec.tool_calls, ensure_ascii=False, default=str) if rec.tool_calls else None,
        intent_ids=json.dumps(rec.intent_ids) if rec.intent_ids else None,
        alternatives=json.dumps(rec.alternatives, ensure_ascii=False) if rec.alternatives else None,
        phrases=json.dumps(rec.phrases, ensure_ascii=False) if rec.phrases else None,
        status=OPEN,
    )
    db.add(turn)
    db.commit()
    return turn.id


def update_saved(db: Session, rec: TurnRecord) -> None:
    """A reason found after the turn was stored (repeated, or not understood by a later turn)."""
    turn = db.get(VoiceTurn, rec.saved_id)
    if turn is None:
        return
    turn.reasons = ",".join(rec.reasons)
    turn.sample = turn.sample and not rec.reasons
    if rec.agent_note:
        turn.agent_note = rec.agent_note
    db.commit()


# --- processing (REQ-BE-145) ----------------------------------------------------------------------


def _json_list(raw: str | None) -> list:
    try:
        value = json.loads(raw or "[]")
    except ValueError:
        return []
    return value if isinstance(value, list) else []


def turn_to_dict(turn: VoiceTurn, names: dict[int, str]) -> dict:
    reasons = [r for r in (turn.reasons or "").split(",") if r]
    return {
        "id": turn.id,
        "created_at": turn.created_at.replace(tzinfo=UTC).isoformat() if turn.created_at else None,
        "device": turn.device_name or "Onbekend apparaat",
        "person": names.get(turn.person_id) if turn.person_id else None,
        "has_audio": bool(turn.audio_file),
        "audio_ms": turn.audio_ms or 0,
        "transcript": turn.transcript or "",
        "alternatives": _json_list(turn.alternatives),  # REQ-BE-153
        "phrase_count": len(_json_list(turn.phrases)),
        "reasons": [{"id": r, "label": REASON_LABELS.get(r, r)} for r in reasons],
        "sample": bool(turn.sample),
        "agent_note": turn.agent_note,
        "answer": turn.answer or "",
        "status": turn.status,
        "corrected_text": turn.corrected_text or "",
        "meaning": turn.meaning or "",
        "processed_by": names.get(turn.processed_by) if turn.processed_by else None,
        "processed_at": turn.processed_at.replace(tzinfo=UTC).isoformat() if turn.processed_at else None,
    }


def list_turns(db: Session, tab: str) -> list[dict]:
    """'todo': the turns still to process; 'done': processed ones and wrong calls; newest first."""
    query = db.query(VoiceTurn)
    if tab == "done":
        query = query.filter(VoiceTurn.status.in_((PROCESSED, WRONG_CALL)))
    else:
        query = query.filter(VoiceTurn.status == OPEN)
    turns = query.order_by(VoiceTurn.created_at.desc(), VoiceTurn.id.desc()).all()
    names = {p.id: p.name for p in db.query(Person)}
    return [turn_to_dict(t, names) for t in turns]


def process(db: Session, turn: VoiceTurn, user: Person, corrected_text: str, meaning: str) -> None:
    turn.corrected_text = corrected_text.strip() or None
    turn.meaning = meaning.strip() or None
    turn.status = PROCESSED
    turn.processed_by, turn.processed_at = user.id, _now()
    db.commit()


def delete(db: Session, turn: VoiceTurn, user: Person, reason: str) -> None:
    """'Foutieve aanroep' keeps the turn, marked; 'Niet relevant' deletes it with its audio."""
    if reason not in DELETE_REASONS:
        raise ValueError("Kies een reden om te verwijderen")
    if reason == "wrong_call":
        turn.status = WRONG_CALL
        turn.processed_by, turn.processed_at = user.id, _now()
        db.commit()
        return
    _remove_audio(turn)
    db.delete(turn)
    db.commit()


def audio_path(turn: VoiceTurn) -> Path | None:
    if not turn.audio_file:
        return None
    path = audio_dir() / turn.audio_file
    return path if path.is_file() else None


def _remove_audio(turn: VoiceTurn) -> None:
    if turn.audio_file:
        try:
            (audio_dir() / turn.audio_file).unlink(missing_ok=True)
        except OSError:
            logger.exception("Removing a voice turn's audio failed")
        turn.audio_file = None


def delete_all(db: Session) -> int:
    """'Alle spraakdata wissen' (REQ-BE-141)."""
    turns = db.query(VoiceTurn).all()
    for turn in turns:
        _remove_audio(turn)
        db.delete(turn)
    db.commit()
    return len(turns)


def purge_expired(db: Session, now: datetime | None = None) -> int:
    """REQ-BE-146: after the retention period the audio goes; an unprocessed turn goes with it."""
    cfg = db.query(VoiceConfig).order_by(VoiceConfig.id).first()
    days = (cfg.retention_days if cfg else None) or DEFAULT_RETENTION_DAYS
    cutoff = (now or _now()) - timedelta(days=days)
    expired = db.query(VoiceTurn).filter(VoiceTurn.created_at < cutoff).all()
    count = 0
    for turn in expired:
        if turn.status == OPEN:
            _remove_audio(turn)
            db.delete(turn)
            count += 1
        elif turn.audio_file:
            _remove_audio(turn)
            count += 1
    db.commit()
    return count


# --- intents (REQ-BE-147, 148) --------------------------------------------------------------------


def intents(db: Session, limit: int | None = None) -> list[VoiceTurn]:
    """Processed turns with a meaning, the most recently saved first."""
    return (
        db.query(VoiceTurn)
        .filter(VoiceTurn.status == PROCESSED, VoiceTurn.meaning.isnot(None), VoiceTurn.meaning != "")
        .order_by(VoiceTurn.processed_at.desc(), VoiceTurn.id.desc())
        .limit(limit or MAX_INTENTS)
        .all()
    )


def intents_prompt(db: Session) -> tuple[str | None, list[int]]:
    """The intents as a part of the system prompt, and their ids; (None, []) while there are none."""
    found = intents(db)
    if not found:
        return None, []
    lines = [INTENTS_HEADER, ""]
    for turn in found:
        parts = [f'Verstaan: "{turn.transcript}"']
        if turn.corrected_text:
            parts.append(f'eigenlijk gezegd: "{turn.corrected_text}"')
        parts.append(f'bedoeling: "{turn.meaning}"')
        lines.append("- " + "; ".join(parts))
    return "\n".join(lines), [t.id for t in found]
