"""AI trainen (REQ-BE-141 .. 147): voice data settings, the right to train the AI, and processing kept turns."""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Person, VoiceConfig, VoiceTurn
from app.services.current_user import get_current_user, require_admin
from app.services.voice import data as voice_data
from app.services.voice import settings as voice_settings

router = APIRouter(prefix="/api")


def require_trainer(user=Depends(get_current_user)):
    """REQ-BE-144: only users with the right; being an administrator is not enough."""
    if not getattr(user, "can_train_ai", False):
        raise HTTPException(403, "Je hebt geen rechten om de AI te trainen")
    return user


class VoiceDataSettings(BaseModel):
    collect_enabled: bool | None = None
    consent: bool = False
    retention_days: int | None = None
    sample_percent: int | None = None


class TrainingRight(BaseModel):
    can_train_ai: bool


class TurnProcess(BaseModel):
    corrected_text: str = ""
    meaning: str = ""


class TurnDelete(BaseModel):
    reason: str = ""


# --- settings (REQ-BE-141) ------------------------------------------------------------------------


@router.get("/admin/voice/data")
def admin_get_voice_data(_admin=Depends(require_admin), db: Session = Depends(get_db)):
    return voice_data.settings_to_dict(db, voice_settings.get_config(db))


@router.put("/admin/voice/data")
def admin_update_voice_data(data: VoiceDataSettings, admin=Depends(require_admin), db: Session = Depends(get_db)):
    cfg = voice_settings.get_config(db)
    if cfg is None:
        cfg = VoiceConfig(enabled=False)
        db.add(cfg)
    try:
        voice_data.apply_settings(
            cfg,
            admin,
            collect_enabled=data.collect_enabled,
            consent=data.consent,
            retention_days=data.retention_days,
            sample_percent=data.sample_percent,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    return voice_data.settings_to_dict(db, cfg)


@router.delete("/admin/voice/data")
def admin_delete_voice_data(_admin=Depends(require_admin), db: Session = Depends(get_db)):
    return {"deleted": voice_data.delete_all(db)}


# --- the right (REQ-BE-144) -----------------------------------------------------------------------


@router.get("/admin/users/{user_id}/ai-training")
def admin_get_training_right(user_id: int, _admin=Depends(require_admin), db: Session = Depends(get_db)):
    person = db.get(Person, user_id)
    if person is None:
        raise HTTPException(404, "Gebruiker niet gevonden")
    return {"can_train_ai": bool(person.can_train_ai)}


@router.put("/admin/users/{user_id}/ai-training")
def admin_set_training_right(
    user_id: int, data: TrainingRight, _admin=Depends(require_admin), db: Session = Depends(get_db)
):
    person = db.get(Person, user_id)
    if person is None:
        raise HTTPException(404, "Gebruiker niet gevonden")
    person.can_train_ai = data.can_train_ai
    db.commit()
    return {"can_train_ai": bool(person.can_train_ai)}


# --- processing kept turns (REQ-BE-145) -----------------------------------------------------------


def _turn(db: Session, turn_id: int) -> VoiceTurn:
    turn = db.get(VoiceTurn, turn_id)
    if turn is None:
        raise HTTPException(404, "Beurt niet gevonden")
    return turn


@router.get("/ai-training/turns")
def list_turns(tab: str = "todo", _user=Depends(require_trainer), db: Session = Depends(get_db)):
    return voice_data.list_turns(db, "done" if tab == "done" else "todo")


@router.get("/ai-training/turns/{turn_id}/audio")
def turn_audio(turn_id: int, _user=Depends(require_trainer), db: Session = Depends(get_db)):
    path = voice_data.audio_path(_turn(db, turn_id))
    if path is None:
        raise HTTPException(404, "De opname is verwijderd")
    return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "private, no-store"})


@router.put("/ai-training/turns/{turn_id}")
def process_turn(turn_id: int, data: TurnProcess, user=Depends(require_trainer), db: Session = Depends(get_db)):
    turn = _turn(db, turn_id)
    voice_data.process(db, turn, user, data.corrected_text[:4000], data.meaning[:4000])
    names = {p.id: p.name for p in db.query(Person)}
    return voice_data.turn_to_dict(turn, names)


@router.post("/ai-training/turns/{turn_id}/delete")
def delete_turn(turn_id: int, data: TurnDelete, user=Depends(require_trainer), db: Session = Depends(get_db)):
    turn = _turn(db, turn_id)
    try:
        voice_data.delete(db, turn, user, data.reason)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}
