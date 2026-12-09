"""Voice tokens (REQ-BE-123): short-lived, for one logged-in device, accepted only by the voice endpoint."""

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.models import Person, PersonApiToken, VoiceToken
from app.services.token_utils import generate_api_token, hash_api_token

LIFETIME = timedelta(hours=1)
PREFIX = "bpv_"  # tells a voice token apart from a device token in a log or a bug report


def _now() -> datetime:
    """Naive UTC, as the database stores it."""
    return datetime.now(UTC).replace(tzinfo=None)


def issue(db: Session, *, person_id: int, api_token_id: int) -> tuple[str, datetime]:
    """A new voice token for the device; returns the token and its expiry (aware, UTC)."""
    now = _now()
    db.query(VoiceToken).filter(VoiceToken.api_token_id == api_token_id, VoiceToken.expires_at <= now).delete()
    plain = PREFIX + generate_api_token()
    expires_at = now + LIFETIME
    db.add(
        VoiceToken(
            person_id=person_id,
            api_token_id=api_token_id,
            token_hash=hash_api_token(plain),
            expires_at=expires_at,
            created_at=now,
        )
    )
    db.commit()
    return plain, expires_at.replace(tzinfo=UTC)


def authenticate(db: Session, token: str) -> Person | None:
    """The user a voice token acts for, or None when it is unknown, expired or its device is revoked."""
    found = authenticate_device(db, token)
    return found[0] if found else None


def authenticate_device(db: Session, token: str) -> tuple[Person, int] | None:
    """The user a voice token acts for and the id of the device token it was issued to."""
    token = (token or "").strip()
    if not token.startswith(PREFIX):
        return None
    record = db.query(VoiceToken).filter(VoiceToken.token_hash == hash_api_token(token)).first()
    if record is None or record.expires_at <= _now():
        return None
    device = db.get(PersonApiToken, record.api_token_id)
    if device is None or device.revoked_at is not None:
        return None
    person = db.get(Person, record.person_id)
    return (person, device.id) if person else None
