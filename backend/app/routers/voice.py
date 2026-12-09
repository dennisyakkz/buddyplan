"""Voice assistant API (REQ-BE-120 .. 130): voice tokens for devices, the voice endpoint, and its settings."""

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import SessionLocal, get_db
from app.services.current_user import get_current_user, require_admin
from app.services.voice import phrases, settings, tokens
from app.services.voice.session import CLOSE_UNAUTHORIZED, CLOSE_UNAVAILABLE, VoiceSession

router = APIRouter(prefix="/api")

VOICE_PATH = "/api/voice/realtime"


class VoiceConfigUpdate(BaseModel):
    # An empty or missing key keeps the stored one: the page never receives it back (REQ-BE-121).
    enabled: bool | None = None
    stt_provider: str | None = None
    stt_key: str | None = None
    clear_stt_key: bool = False
    stt_region: str | None = None
    tts_provider: str | None = None
    tts_key: str | None = None
    clear_tts_key: bool = False
    tts_region: str | None = None
    language: str | None = None
    voice: str | None = None
    extra_words: str | None = None  # REQ-BE-152


def _voice_url(request: Request) -> str:
    """The voice endpoint as the device reaches it, also behind a reverse proxy that terminates TLS."""
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",")[0]
    scheme = "wss" if proto in ("https", "wss") else "ws"
    return f"{scheme}://{host.strip()}{VOICE_PATH}"


@router.post("/app/voice-token")
def issue_voice_token(request: Request, user=Depends(get_current_user), db: Session = Depends(get_db)):
    """REQ-BE-123: a voice token for the logged-in device that asks."""
    api_token_id = getattr(request.state, "api_token_id", None)
    if api_token_id is None:
        raise HTTPException(403, "Alleen een ingelogd apparaat kan een spraaktoken krijgen")
    if not settings.is_available(db):
        raise HTTPException(503, settings.UNAVAILABLE_MESSAGE)
    token, expires_at = tokens.issue(db, person_id=user.id, api_token_id=api_token_id)
    return {"url": _voice_url(request), "token": token, "expires_at": expires_at.isoformat()}


@router.websocket("/voice/realtime")
async def voice_realtime(websocket: WebSocket):
    """REQ-BE-124: the voice endpoint. A refused connection is accepted, told why, and closed, because the
    server cannot answer a WebSocket handshake with an HTTP status of its own choosing."""
    header = websocket.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    db = SessionLocal()
    try:
        found = tokens.authenticate_device(db, token)
        user, api_token_id = found if found else (None, None)
        available = settings.is_available(db)
        if user is not None:
            db.expunge(user)
    finally:
        db.close()
    await websocket.accept()
    if user is None:
        await _refuse(websocket, CLOSE_UNAUTHORIZED, "invalid_token", "Niet ingelogd: het spraaktoken is ongeldig.")
        return
    if not available:
        await _refuse(websocket, CLOSE_UNAVAILABLE, "voice_unavailable", settings.UNAVAILABLE_MESSAGE)
        return
    await VoiceSession(websocket, user, api_token_id=api_token_id).run()


async def _refuse(websocket: WebSocket, code: int, error_code: str, message: str) -> None:
    await websocket.send_json(
        {"type": "error", "error": {"type": "invalid_request_error", "code": error_code, "message": message}}
    )
    await websocket.close(code=code, reason=message[:120])


@router.get("/admin/voice/config")
def admin_get_voice_config(_admin=Depends(require_admin), db: Session = Depends(get_db)):
    return settings.config_to_dict(db)


@router.put("/admin/voice/config")
def admin_update_voice_config(data: VoiceConfigUpdate, _admin=Depends(require_admin), db: Session = Depends(get_db)):
    try:
        settings.update_config(db, **data.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return settings.config_to_dict(db)


@router.get("/admin/voice/word-list")
def admin_voice_word_list(_admin=Depends(require_admin), db: Session = Depends(get_db)):
    """The word list as it is now given to speech to text (REQ-BE-152)."""
    words = phrases.build(db)
    return {"words": words, "count": len(words), "max": phrases.MAX_PHRASES}
