"""The word list given to speech to text with each voice turn (REQ-BE-151), so it prefers the names and terms
of this instance over words that sound alike."""

import json
import logging
import threading
import time
from datetime import date, timedelta

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import AgendaItem, Person, Task, VoiceConfig, VoiceTurn
from app.services import recurrence
from app.services.voice import data as voice_data

logger = logging.getLogger(__name__)

MAX_PHRASES = 500
DAYS_BEFORE, DAYS_AFTER = 7, 30
CACHE_SECONDS = 5 * 60

# REQ-BE-152
MAX_EXTRA_LINES = 200
MAX_EXTRA_LENGTH = 100

_cache: tuple[float, list[str]] | None = None
_cache_lock = threading.Lock()


def extra_words(text: str | None) -> list[str]:
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def check_extra_words(text: str) -> str:
    """The extra words as stored, or ValueError with the reason in Dutch (REQ-BE-152)."""
    lines = extra_words(text)
    if len(lines) > MAX_EXTRA_LINES:
        raise ValueError(f"Hoogstens {MAX_EXTRA_LINES} extra woorden")
    for line in lines:
        if len(line) > MAX_EXTRA_LENGTH:
            raise ValueError(f"Een extra woord is hoogstens {MAX_EXTRA_LENGTH} tekens: '{line[:30]}…'")
    return "\n".join(lines)


def _occurs_in(item, start: date, end: date) -> bool:
    """Whether a task or agenda item occurs on a date from start up to end."""
    if item.anchor_date is None or item.anchor_date > end:
        return False
    if item.end_date is not None and item.end_date < start:
        return False
    weekdays = item.get_weekdays() if isinstance(item, Task) else _weekdays(item.repeat_weekdays)
    last = getattr(item, "last_date", None)
    day = start
    while day <= end:
        if recurrence.occurs_on_date(item.repeat_type, weekdays, item.anchor_date, item.end_date, day, last):
            return True
        day += timedelta(days=1)
    return False


def _weekdays(raw: str | None) -> list[int]:
    try:
        value = json.loads(raw or "[]")
    except ValueError:
        return []
    return value if isinstance(value, list) else []


def build(db: Session, today: date | None = None) -> list[str]:
    """The word list now, in the order of REQ-BE-151, without duplicates, at most MAX_PHRASES."""
    today = today or date.today()
    start, end = today - timedelta(days=DAYS_BEFORE), today + timedelta(days=DAYS_AFTER)
    cfg = db.query(VoiceConfig).order_by(VoiceConfig.id).first()
    groups: list[list[str]] = [extra_words(cfg.extra_words if cfg else None)]

    names = []
    for (name,) in db.query(Person.name).order_by(Person.sort_order, Person.id):
        names.append(name)
        names.append(name.split()[0] if name.split() else "")
    groups.append(names)

    titles = []
    for model in (Task, AgendaItem):
        candidates = db.query(model).filter(
            model.anchor_date.isnot(None),
            model.anchor_date <= end,
            or_(model.end_date.is_(None), model.end_date >= start),
        )
        titles += [
            item.title for item in candidates.order_by(model.anchor_date, model.id) if _occurs_in(item, start, end)
        ]
    groups.append(titles)

    groups.append(
        [
            t
            for (t,) in db.query(VoiceTurn.corrected_text)
            .filter(VoiceTurn.status == voice_data.PROCESSED, VoiceTurn.corrected_text.isnot(None))
            .order_by(VoiceTurn.processed_at.desc())
        ]
    )

    phrases, seen = [], set()
    for group in groups:
        for phrase in group:
            phrase = " ".join((phrase or "").split())
            if phrase and phrase.lower() not in seen:
                seen.add(phrase.lower())
                phrases.append(phrase)
                if len(phrases) == MAX_PHRASES:
                    return phrases
    return phrases


def current() -> list[str]:
    """The word list for a turn: reused for at most CACHE_SECONDS; [] when it cannot be built."""
    global _cache
    with _cache_lock:
        if _cache and time.monotonic() - _cache[0] < CACHE_SECONDS:
            return _cache[1]
    try:
        db = SessionLocal()
        try:
            phrases = build(db)
        finally:
            db.close()
    except Exception:
        logger.exception("Building the word list for speech to text failed")
        return []
    with _cache_lock:
        _cache = (time.monotonic(), phrases)
    return phrases


def clear_cache() -> None:
    global _cache
    with _cache_lock:
        _cache = None
