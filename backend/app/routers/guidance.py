"""The API of task guidance (REQ-BE-170 .. 188)."""

import hashlib
import json
from datetime import date

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import DATA_DIR, get_db
from app.models import Announcement, CaregiverAlert, DutyBlock, Person, Routine, StepTemplate, Task, TaskStep
from app.services import guidance, task_steps
from app.services.current_user import get_current_user, is_wall_tablet, require_admin
from app.services.dashboard_service import PersonService

router = APIRouter(prefix="/api")

SPEECH_DIR = DATA_DIR / "announce-speech"


def _task_for_manager(db: Session, task_id: int, user) -> Task:
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(404, "Taak niet gevonden")
    if task.person_id is None or not PersonService(db).can_manage_tasks(task.person_id, user.id):
        raise HTTPException(403, "Geen rechten om taken te beheren voor deze gebruiker")
    return task


def _parse_day(value: str | None) -> date:
    if not value:
        return guidance.local_now().date()
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(400, "Ongeldige datum") from exc


# --- a task's guidance settings and steps (REQ-BE-170 .. 178, REQ-BE-180, REQ-BE-181) -----------------


class TaskGuidanceUpdate(BaseModel):
    step_mode: str | None = None
    moment_kind: str = "today"
    moment_time: str | None = None
    moment_end: str | None = None
    moment_task_id: int | None = None
    moment_agenda_item_id: int | None = None
    moment_minutes: int | None = None
    duration_estimate: int = 5
    duration_pinned: bool = False
    missed: str = "catch_up"
    followup_enabled: bool = True
    followup_minutes: list[int] | None = None
    quiet_hours: bool = False


def task_guidance_dict(db: Session, task: Task) -> dict:
    return {
        "task_id": task.id,
        "step_mode": task.step_mode,
        "steps": task_steps.steps_to_list(task),
        "moment_kind": task.moment_kind or "today",
        "moment_time": task.moment_time,
        "moment_end": task.moment_end,
        "moment_task_id": task.moment_task_id,
        "moment_agenda_item_id": task.moment_agenda_item_id,
        "moment_minutes": task.moment_minutes,
        "routine_id": task.routine_id,
        "duration_estimate": task.duration_estimate or 5,
        "duration_learned": guidance.learned_duration(db, task),
        "duration_pinned": task.duration_pinned,
        "missed": task.missed or "catch_up",
        "followup_enabled": task.followup_enabled,
        "followup_minutes": guidance.chain_minutes(guidance.settings_for(db, task.person_id), task)
        if task.followup_minutes
        else None,
        "quiet_hours": task.quiet_hours,
    }


@router.get("/tasks/{task_id}/guidance")
def get_task_guidance(task_id: int, user=Depends(get_current_user), db: Session = Depends(get_db)):
    task = _task_for_manager(db, task_id, user)
    result = task_guidance_dict(db, task)
    db.commit()
    return result


@router.put("/tasks/{task_id}/guidance")
def update_task_guidance(
    task_id: int, data: TaskGuidanceUpdate, user=Depends(get_current_user), db: Session = Depends(get_db)
):
    task = _task_for_manager(db, task_id, user)
    payload = data.model_dump()
    for key, value in task_steps.check_moment(db, task.person_id, payload, own_task_id=task.id).items():
        setattr(task, key, value)
    if data.step_mode is not None and data.step_mode not in ("steps", "explain"):
        raise HTTPException(400, "Onbekende stapmodus")
    if data.step_mode:
        task.step_mode = data.step_mode
    if not 1 <= data.duration_estimate <= 600:
        raise HTTPException(400, "De duur is 1 tot 600 minuten")
    task.duration_estimate = data.duration_estimate
    task.duration_pinned = data.duration_pinned
    if data.missed not in ("catch_up", "lapse"):
        raise HTTPException(400, "Kies 'Inhalen' of 'Vervalt'")
    task.missed = data.missed
    task.followup_enabled = data.followup_enabled
    task.followup_minutes = (
        None if data.followup_minutes is None else json.dumps(guidance.check_chain_minutes(data.followup_minutes))
    )
    task.quiet_hours = data.quiet_hours
    db.commit()
    return task_guidance_dict(db, task)


class StepsUpdate(BaseModel):
    steps: list[dict]


@router.put("/tasks/{task_id}/steps")
def update_steps(task_id: int, data: StepsUpdate, user=Depends(get_current_user), db: Session = Depends(get_db)):
    task = _task_for_manager(db, task_id, user)
    task = task_steps.set_steps(db, task, data.steps)
    return task_guidance_dict(db, task)


@router.post("/step-photos")
async def upload_step_photo(file: UploadFile = File(...), user=Depends(get_current_user)):
    data = await file.read(task_steps.MAX_PHOTO_BYTES + 1)
    return {"photo": task_steps.save_photo(data)}


@router.get("/step-photos/{name}")
def get_step_photo(name: str, request: Request, user=Depends(get_current_user), db: Session = Depends(get_db)):
    """Only for users and devices that may see the task (REQ-BE-171)."""
    task = task_steps.photo_task(db, name)
    if task is None:
        from app.models import StepTemplate as _Template

        in_template = any(name in (t.steps_json or "") for t in db.query(_Template).all())
        if not in_template:
            raise HTTPException(404, "Foto niet gevonden")
    elif task.person_id not in guidance.visible_person_ids(db, user, is_wall_tablet(request)):
        raise HTTPException(404, "Foto niet gevonden")
    return FileResponse(task_steps.photo_file(name), headers={"Cache-Control": "private, max-age=86400"})


# --- templates (REQ-BE-173) ------------------------------------------------------------------------


class TemplateCreate(BaseModel):
    task_id: int
    name: str


class TemplateRename(BaseModel):
    name: str


@router.get("/step-templates")
def list_templates(user=Depends(get_current_user), db: Session = Depends(get_db)):
    task_steps.ensure_builtin_templates(db)  # also after a restore of an older database
    rows = db.query(StepTemplate).order_by(StepTemplate.builtin.desc(), StepTemplate.name).all()
    return [task_steps.template_to_dict(r) | {"can_change": task_steps.may_change_template(r, user)} for r in rows]


@router.post("/step-templates")
def create_template(data: TemplateCreate, user=Depends(get_current_user), db: Session = Depends(get_db)):
    task = _task_for_manager(db, data.task_id, user)
    return task_steps.template_to_dict(task_steps.save_template(db, task, data.name, user))


def _template(db: Session, template_id: int, user, change: bool) -> StepTemplate:
    row = db.get(StepTemplate, template_id)
    if row is None:
        raise HTTPException(404, "Sjabloon niet gevonden")
    if change and not task_steps.may_change_template(row, user):
        raise HTTPException(403, "Dit sjabloon kun je niet wijzigen")
    return row


@router.put("/step-templates/{template_id}")
def rename_template(
    template_id: int, data: TemplateRename, user=Depends(get_current_user), db: Session = Depends(get_db)
):
    row = _template(db, template_id, user, change=True)
    return task_steps.template_to_dict(task_steps.rename_template(db, row, data.name))


@router.delete("/step-templates/{template_id}")
def delete_template(template_id: int, user=Depends(get_current_user), db: Session = Depends(get_db)):
    task_steps.delete_template(db, _template(db, template_id, user, change=True))
    return {"ok": True}


@router.post("/tasks/{task_id}/apply-template/{template_id}")
def apply_template(task_id: int, template_id: int, user=Depends(get_current_user), db: Session = Depends(get_db)):
    task = _task_for_manager(db, task_id, user)
    task = task_steps.apply_template(db, task, _template(db, template_id, user, change=False))
    return task_guidance_dict(db, task)


# --- routines (REQ-BE-175) -------------------------------------------------------------------------


class RoutineSave(BaseModel):
    name: str
    moment_kind: str = "today"
    moment_time: str | None = None
    moment_end: str | None = None
    moment_task_id: int | None = None
    moment_agenda_item_id: int | None = None
    moment_minutes: int | None = None
    task_ids: list[int] = []


def _require_manager(db: Session, person_id: int, user) -> None:
    if not PersonService(db).can_manage_tasks(person_id, user.id):
        raise HTTPException(403, "Geen rechten om taken te beheren voor deze gebruiker")


@router.get("/persons/{person_id}/routines")
def list_routines(person_id: int, user=Depends(get_current_user), db: Session = Depends(get_db)):
    _require_manager(db, person_id, user)
    rows = db.query(Routine).filter(Routine.person_id == person_id).order_by(Routine.id).all()
    return [task_steps.routine_to_dict(db, r) for r in rows]


@router.post("/persons/{person_id}/routines")
def create_routine(person_id: int, data: RoutineSave, user=Depends(get_current_user), db: Session = Depends(get_db)):
    _require_manager(db, person_id, user)
    return task_steps.routine_to_dict(db, task_steps.save_routine(db, person_id, data.model_dump()))


def _routine(db: Session, routine_id: int, user) -> Routine:
    routine = db.get(Routine, routine_id)
    if routine is None:
        raise HTTPException(404, "Routine niet gevonden")
    _require_manager(db, routine.person_id, user)
    return routine


@router.put("/routines/{routine_id}")
def update_routine(routine_id: int, data: RoutineSave, user=Depends(get_current_user), db: Session = Depends(get_db)):
    routine = _routine(db, routine_id, user)
    routine = task_steps.save_routine(db, routine.person_id, data.model_dump(), routine)
    return task_steps.routine_to_dict(db, routine)


@router.delete("/routines/{routine_id}")
def delete_routine(routine_id: int, user=Depends(get_current_user), db: Session = Depends(get_db)):
    task_steps.delete_routine(db, _routine(db, routine_id, user))
    return {"ok": True}


# --- a person's support profile, roster; system settings (REQ-BE-183 .. 186) -------------------------


def _person(db: Session, person_id: int) -> Person:
    person = db.get(Person, person_id)
    if person is None:
        raise HTTPException(404, "Gebruiker niet gevonden")
    return person


@router.get("/admin/users/{user_id}/guidance")
def get_person_guidance(user_id: int, _admin=Depends(require_admin), db: Session = Depends(get_db)):
    _person(db, user_id)
    result = guidance.settings_to_dict(guidance.settings_for(db, user_id))
    db.commit()
    return result | {"profiles": guidance.PROFILES, "profile_names": guidance.PROFILE_NAMES}


@router.put("/admin/users/{user_id}/guidance")
def update_person_guidance(user_id: int, data: dict, _admin=Depends(require_admin), db: Session = Depends(get_db)):
    _person(db, user_id)
    return guidance.settings_to_dict(guidance.update_settings(db, user_id, data))


class DutyBlockIn(BaseModel):
    weekday: int
    start_time: str
    end_time: str
    caregiver_id: int


class RosterUpdate(BaseModel):
    blocks: list[DutyBlockIn]


def _roster(db: Session, person_id: int) -> list[dict]:
    rows = (
        db.query(DutyBlock)
        .filter(DutyBlock.person_id == person_id)
        .order_by(DutyBlock.weekday, DutyBlock.start_time, DutyBlock.id)
        .all()
    )
    return [
        {
            "id": b.id,
            "weekday": b.weekday,
            "start_time": b.start_time,
            "end_time": b.end_time,
            "caregiver_id": b.caregiver_id,
        }
        for b in rows
    ]


@router.get("/admin/users/{user_id}/duty-roster")
def get_roster(user_id: int, _admin=Depends(require_admin), db: Session = Depends(get_db)):
    _person(db, user_id)
    return {"blocks": _roster(db, user_id)}


@router.put("/admin/users/{user_id}/duty-roster")
def update_roster(user_id: int, data: RosterUpdate, _admin=Depends(require_admin), db: Session = Depends(get_db)):
    _person(db, user_id)
    for block in data.blocks:
        if not 0 <= block.weekday <= 6:
            raise HTTPException(400, "Ongeldige dag")
        if not guidance.valid_hm(block.start_time) or not guidance.valid_hm(block.end_time):
            raise HTTPException(400, "Tijden zijn als 08:00")
        if block.start_time == block.end_time:
            raise HTTPException(400, "Een blok moet een begin- en eindtijd hebben die verschillen")
        caregiver = db.get(Person, block.caregiver_id)
        if caregiver is None or not caregiver.can_login:
            raise HTTPException(400, "Een begeleider is iemand die kan inloggen")
    db.query(DutyBlock).filter(DutyBlock.person_id == user_id).delete()
    for block in data.blocks:
        db.add(DutyBlock(person_id=user_id, **block.model_dump()))
    db.commit()
    return {"blocks": _roster(db, user_id)}


class ConfigUpdate(BaseModel):
    spread: str
    wait_minutes: int = 5


@router.get("/admin/guidance-config")
def get_guidance_config(_admin=Depends(require_admin), db: Session = Depends(get_db)):
    cfg = guidance.get_config(db)
    db.commit()
    return {"spread": cfg.spread, "wait_minutes": cfg.wait_minutes}


@router.put("/admin/guidance-config")
def update_guidance_config(data: ConfigUpdate, _admin=Depends(require_admin), db: Session = Depends(get_db)):
    if data.spread not in ("all", "round_robin"):
        raise HTTPException(400, "Kies 'Iedereen tegelijk' of 'Om de beurt'")
    if not 1 <= data.wait_minutes <= 60:
        raise HTTPException(400, "De wachttijd is 1 tot 60 minuten")
    cfg = guidance.get_config(db)
    cfg.spread, cfg.wait_minutes = data.spread, data.wait_minutes
    db.commit()
    return {"spread": cfg.spread, "wait_minutes": cfg.wait_minutes}


# --- devices: now, next and the actions (REQ-BE-187) ------------------------------------------------


@router.get("/guidance")
def device_guidance(
    request: Request, response: Response, user=Depends(get_current_user), db: Session = Depends(get_db)
):
    body = guidance.device_view(db, user, is_wall_tablet(request))
    response.headers["Cache-Control"] = "no-store"
    response.headers["ETag"] = f'"{body["revision"]}"'
    if request.headers.get("If-None-Match") == f'"{body["revision"]}"':
        return Response(status_code=304, headers={"ETag": f'"{body["revision"]}"'})
    return body


ACTIONS = ("start", "step", "done", "later", "busy", "cant", "help", "decline", "pick")


@router.post("/guidance/{task_id}/{action}")
def guidance_action(
    task_id: int,
    action: str,
    request: Request,
    date_str: str | None = Query(None, alias="date"),
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if action not in ACTIONS:
        raise HTTPException(404, "Onbekende actie")
    task = db.get(Task, task_id)
    if task is None or task.person_id is None:
        raise HTTPException(404, "Taak niet gevonden")
    wall = is_wall_tablet(request)
    allowed = (
        task.person_id == user.id
        or getattr(user, "is_admin", False)
        or wall
        or PersonService(db).can_manage_tasks(task.person_id, user.id)
    )
    if not allowed:
        raise HTTPException(403, "Geen rechten voor deze taak")
    return guidance.act(db, task, _parse_day(date_str), action, user, wall)


class AlertAnswer(BaseModel):
    answer: str
    time: str | None = None


def _alert(db: Session, alert_id: int, user) -> CaregiverAlert:
    alert = db.get(CaregiverAlert, alert_id)
    if alert is None or not guidance.may_answer(db, alert, user):
        raise HTTPException(404, "Melding niet gevonden")
    return alert


@router.get("/guidance/alerts")
def list_alerts(user=Depends(get_current_user), db: Session = Depends(get_db)):
    return guidance.open_alerts(db, user)


@router.get("/guidance/alerts/{alert_id}")
def get_alert(alert_id: int, user=Depends(get_current_user), db: Session = Depends(get_db)):
    return guidance.alert_dict(db, _alert(db, alert_id, user))


@router.post("/guidance/alerts/{alert_id}/opened")
def alert_opened(alert_id: int, user=Depends(get_current_user), db: Session = Depends(get_db)):
    alert = _alert(db, alert_id, user)
    alert.opened = True
    db.commit()
    return {"ok": True}


@router.post("/guidance/alerts/{alert_id}/answer")
def alert_answer(alert_id: int, data: AlertAnswer, user=Depends(get_current_user), db: Session = Depends(get_db)):
    return guidance.answer_alert(db, _alert(db, alert_id, user), user, data.answer, data.time)


# --- Echo Shows: announcements (REQ-BE-188) ---------------------------------------------------------


def speech_available(db: Session) -> bool:
    from app.services.voice import settings as voice_settings

    cfg = voice_settings.get_config(db)
    return bool(cfg and cfg.tts_provider in voice_settings.TTS_PROVIDERS and cfg.tts_key and cfg.tts_region)


def _announcement_dict(a: Announcement, speech: bool) -> dict:
    return {
        "id": a.id,
        "person_id": a.person_id,
        "kind": a.kind,
        "sound": "reminder",
        "text": a.text,
        "priority": a.priority,
        "expires_at": a.expires_at.replace(tzinfo=guidance.TZ).isoformat(),
        "speech_url": f"/api/app/announcements/{a.id}/speech.wav" if speech else None,
    }


@router.get("/app/announcements")
def list_announcements(
    request: Request,
    device_id: str = Query(..., min_length=1, max_length=64),
    person_ids: str = Query(""),
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        wanted = [int(p) for p in person_ids.split(",") if p.strip()]
    except ValueError as exc:
        raise HTTPException(400, "Ongeldige personen") from exc
    visible = set(guidance.visible_person_ids(db, user, is_wall_tablet(request)))
    rows = guidance.pending_announcements(db, device_id, [p for p in wanted if p in visible])
    speech = speech_available(db)
    return {"announcements": [_announcement_dict(a, speech) for a in rows]}


def _announcement(db: Session, announcement_id: int, request: Request, user) -> Announcement:
    a = db.get(Announcement, announcement_id)
    if a is None or a.person_id not in guidance.visible_person_ids(db, user, is_wall_tablet(request)):
        raise HTTPException(404, "Aankondiging niet gevonden")
    return a


@router.get("/app/announcements/{announcement_id}/speech.wav")
def announcement_speech(
    announcement_id: int, request: Request, user=Depends(get_current_user), db: Session = Depends(get_db)
):
    """The spoken text as WAV, 16-bit PCM mono 24 kHz, made once (REQ-BE-188)."""
    a = _announcement(db, announcement_id, request, user)
    return _wav_of(db, SPEECH_DIR / f"{a.id}.wav", a.text, a.person_id)


def _wav_of(db: Session, path, text: str, person_id: int | None) -> FileResponse:
    """text spoken as WAV at path, 16-bit PCM mono 24 kHz, made once."""
    if not path.is_file():
        if not speech_available(db):
            raise HTTPException(503, "Er is geen spraakdienst ingesteld")
        from app.services.voice import settings as voice_settings
        from app.services.voice import speech

        cfg = voice_settings.get_config(db)
        try:
            pcm = speech.synthesize(speech.make_tts(cfg), text, cfg.language, cfg.voice, person_id)
        except speech.SpeechUnavailable as exc:
            raise HTTPException(503, "De spraakdienst gaf geen geluid") from exc
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(speech.wav(pcm, 24000))
        tmp.replace(path)
    return FileResponse(path, media_type="audio/wav")


@router.get("/app/steps/{step_id}/speech.wav")
def step_speech(step_id: int, request: Request, user=Depends(get_current_user), db: Session = Depends(get_db)):
    """A step's text spoken, for a step read out as it is shown (REQ-BE-188, REQ-ECH-070)."""
    step = db.get(TaskStep, step_id)
    task = db.get(Task, step.task_id) if step is not None else None
    if task is None or task.person_id not in guidance.visible_person_ids(db, user, is_wall_tablet(request)):
        raise HTTPException(404, "Stap niet gevonden")
    digest = hashlib.sha256(step.text.encode()).hexdigest()[:12]
    return _wav_of(db, SPEECH_DIR / "steps" / f"{step.id}-{digest}.wav", step.text, task.person_id)


class ResultIn(BaseModel):
    device_id: str
    status: str
    reason: str | None = None


@router.post("/app/announcements/{announcement_id}/result")
def announcement_result(
    announcement_id: int,
    data: ResultIn,
    request: Request,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    a = _announcement(db, announcement_id, request, user)
    guidance.record_result(db, a, data.device_id[:64], data.status, data.reason)
    return {"ok": True}


def purge_speech(db: Session) -> None:
    """Speech files of announcements that are gone (run with purge_announcements)."""
    if not SPEECH_DIR.is_dir():
        return
    ids = {str(r[0]) for r in db.query(Announcement.id)}
    for path in SPEECH_DIR.glob("*.wav"):
        if path.stem not in ids:
            path.unlink(missing_ok=True)
    steps = {f"{i}-{hashlib.sha256(t.encode()).hexdigest()[:12]}" for i, t in db.query(TaskStep.id, TaskStep.text)}
    for path in (SPEECH_DIR / "steps").glob("*.wav"):
        if path.stem not in steps:  # the step is gone or says something else now
            path.unlink(missing_ok=True)


@router.get("/persons/{person_id}/guidance-choices")
def guidance_choices(person_id: int, user=Depends(get_current_user), db: Session = Depends(get_db)):
    """What the website offers for 'Na <taak>' and '<minuten> minuten voor <afspraak>' (REQ-BE-174)."""
    from app.models import AgendaItem

    _require_manager(db, person_id, user)
    tasks = db.query(Task).filter(Task.person_id == person_id).order_by(Task.title, Task.id).all()
    items = (
        db.query(AgendaItem)
        .filter(AgendaItem.person_id == person_id, AgendaItem.start_time.isnot(None))
        .order_by(AgendaItem.anchor_date.desc(), AgendaItem.start_time)
        .limit(200)
        .all()
    )
    return {
        "tasks": [{"id": t.id, "title": t.title, "routine_id": t.routine_id} for t in tasks],
        "agenda_items": [
            {
                "id": i.id,
                "title": i.title,
                "start_time": i.start_time,
                "anchor_date": i.anchor_date.isoformat() if i.anchor_date else None,
                "repeat_type": i.repeat_type,
            }
            for i in items
        ],
        "home_assistant": False,  # REQ-BE-174: its moments are not offered until it is connected
    }
