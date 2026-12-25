"""Step plans, step photos, templates and routines (REQ-BE-170 .. 175).

Pictograms for steps come from the icon library that ships with the backend (Material Symbols, Apache
License 2.0), until a pictogram set is chosen (REQ-BE-173).
"""

import io
import json
import secrets
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.database import DATA_DIR
from app.icons import load_icons
from app.models import Routine, StepTemplate, Task, TaskStep
from app.services import guidance

MAX_STEPS = 20
MAX_TEXT = 120
MIN_TIMER, MAX_TIMER = 5, 3600
MAX_PHOTO_BYTES = 5 * 1024 * 1024
PHOTO_SIDE = 1024
PHOTO_DIR = DATA_DIR / "step-photos"

BUILTIN_TEMPLATES = [
    (
        "Tanden poetsen",
        [
            ("Pak je tandenborstel", "md:dentistry", None),
            ("Doe tandpasta op de borstel", "md:dentistry", None),
            ("Poets je tanden", "md:dentistry", 120),
            ("Spoel je mond", "md:water_drop", None),
            ("Zet de tandenborstel terug", "md:dentistry", None),
        ],
    ),
    (
        "Douchen",
        [
            ("Pak een handdoek en schone kleren", "md:dry", None),
            ("Zet de douche aan", "md:shower", None),
            ("Was je lijf met zeep", "md:soap", None),
            ("Spoel de zeep af", "md:shower", None),
            ("Zet de douche uit", "md:shower", None),
            ("Droog je af", "md:dry", None),
        ],
    ),
    (
        "Aankleden",
        [
            ("Onderbroek en sokken aan", "md:checkroom", None),
            ("Broek of rok aan", "md:checkroom", None),
            ("Shirt of trui aan", "md:checkroom", None),
            ("Schoenen aan", "md:checkroom", None),
        ],
    ),
    (
        "Tas inpakken",
        [
            ("Kijk wat je vandaag nodig hebt", "md:backpack", None),
            ("Lunch en drinken in je tas", "md:lunch_dining", None),
            ("Boeken en spullen in je tas", "md:backpack", None),
            ("Jas en sleutels pakken", "md:key", None),
        ],
    ),
    (
        "Tafel dekken",
        [
            ("Zet de borden op tafel", "md:restaurant", None),
            ("Leg het bestek erbij", "md:flatware", None),
            ("Zet de glazen neer", "md:water_drop", None),
            ("Leg de servetten erbij", "md:restaurant", None),
        ],
    ),
]


def ensure_builtin_templates(db: Session) -> None:
    for name, steps in BUILTIN_TEMPLATES:
        row = db.query(StepTemplate).filter(StepTemplate.name == name).first()
        if row is None:
            row = StepTemplate(name=name, builtin=True)
            db.add(row)
        if row.builtin:
            row.steps_json = json.dumps(
                [{"text": t, "icon": i, "photo": None, "timer_seconds": s} for t, i, s in steps]
            )
    db.commit()


# --- steps (REQ-BE-170, REQ-BE-171) ----------------------------------------------------------------


def _icon_ids() -> set[str]:
    return {i["id"] for i in load_icons()}


def check_steps(task: Task, steps: list[dict]) -> list[dict]:
    """The steps as given, checked; a photo must be one of this task's."""
    if len(steps) > MAX_STEPS:
        raise HTTPException(400, f"Een stappenplan heeft hoogstens {MAX_STEPS} stappen")
    icons = _icon_ids()
    own_photos = {s.photo for s in task.steps if s.photo}
    out = []
    for index, step in enumerate(steps, start=1):
        text = (step.get("text") or "").strip()
        if not text:
            raise HTTPException(400, f"Stap {index} heeft geen tekst")
        if len(text) > MAX_TEXT:
            raise HTTPException(400, f"De tekst van stap {index} is langer dan {MAX_TEXT} tekens")
        icon = step.get("icon") or None
        if icon and icon not in icons:
            raise HTTPException(400, f"Stap {index}: onbekend pictogram")
        photo = step.get("photo") or None
        if photo and photo not in own_photos and not _pending_photo(photo):
            raise HTTPException(400, f"Stap {index}: onbekende foto")
        timer = step.get("timer_seconds")
        if timer is not None:
            timer = int(timer)
            if not MIN_TIMER <= timer <= MAX_TIMER:
                raise HTTPException(400, f"Stap {index}: een timer duurt 5 seconden tot 60 minuten")
        out.append({"text": text, "icon": icon if not photo else None, "photo": photo, "timer_seconds": timer})
    return out


def set_steps(db: Session, task: Task, steps: list[dict]) -> Task:
    """Replaces the task's step plan; photos no step uses any more are deleted."""
    checked = check_steps(task, steps)
    old_photos = {s.photo for s in task.steps if s.photo}
    if checked and not task.step_mode and task.person_id is not None:
        task.step_mode = guidance.settings_for(db, task.person_id).step_mode  # REQ-BE-172
    task.steps.clear()
    db.flush()
    for position, step in enumerate(checked):
        task.steps.append(TaskStep(position=position, **step))
    db.commit()
    db.refresh(task)
    used = {s.photo for s in task.steps if s.photo}
    for name in old_photos - used:
        delete_photo(name)
    for name in used:
        _claim_photo(name)
    return task


def steps_to_list(task: Task) -> list[dict]:
    return [guidance.step_to_dict(s) | {"photo": s.photo} for s in task.steps]


# --- photos (REQ-BE-171) -------------------------------------------------------------------------


def _photo_path(name: str) -> Path:
    if not name or "/" in name or "\\" in name or name.startswith("."):
        raise HTTPException(404, "Foto niet gevonden")
    return PHOTO_DIR / name


def _pending_photo(name: str) -> bool:
    """An uploaded photo no step holds yet."""
    try:
        return (PHOTO_DIR / "pending" / name).is_file()
    except OSError:
        return False


def _claim_photo(name: str) -> None:
    pending = PHOTO_DIR / "pending" / name
    if pending.is_file():
        pending.replace(PHOTO_DIR / name)


def save_photo(data: bytes) -> str:
    """Scales a JPEG or PNG down to at most 1024 pixels and keeps it until a step takes it."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(400, "Een foto is hoogstens 5 MB")
    try:
        image = Image.open(io.BytesIO(data))
        kind = image.format
        image = ImageOps.exif_transpose(image)
    except (UnidentifiedImageError, OSError) as exc:
        raise HTTPException(400, "Alleen JPEG- en PNG-foto's") from exc
    if kind not in ("JPEG", "PNG"):
        raise HTTPException(400, "Alleen JPEG- en PNG-foto's")
    image.thumbnail((PHOTO_SIDE, PHOTO_SIDE))
    name = secrets.token_hex(16) + (".jpg" if kind == "JPEG" else ".png")
    (PHOTO_DIR / "pending").mkdir(parents=True, exist_ok=True)
    out = PHOTO_DIR / "pending" / name
    if kind == "JPEG":
        image.convert("RGB").save(out, "JPEG", quality=85)
    else:
        image.save(out, "PNG", optimize=True)
    return name


def photo_file(name: str) -> Path:
    path = _photo_path(name)
    if not path.is_file():
        raise HTTPException(404, "Foto niet gevonden")
    return path


def photo_task(db: Session, name: str) -> Task | None:
    step = db.query(TaskStep).filter(TaskStep.photo == name).first()
    return db.get(Task, step.task_id) if step else None


def delete_photo(name: str) -> None:
    try:
        _photo_path(name).unlink(missing_ok=True)
    except (HTTPException, OSError):
        pass


def delete_task_photos(task: Task) -> None:
    for step in task.steps:
        if step.photo:
            delete_photo(step.photo)


def _copy_photo(name: str) -> str | None:
    try:
        source = photo_file(name)
    except HTTPException:
        return None
    copy = secrets.token_hex(16) + source.suffix
    (PHOTO_DIR / "pending").mkdir(parents=True, exist_ok=True)
    (PHOTO_DIR / "pending" / copy).write_bytes(source.read_bytes())
    return copy


# --- templates (REQ-BE-173) ------------------------------------------------------------------------


def template_to_dict(row: StepTemplate) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "builtin": row.builtin,
        "created_by_id": row.created_by_id,
        "steps": json.loads(row.steps_json or "[]"),
    }


def may_change_template(row: StepTemplate, user) -> bool:
    return not row.builtin and (getattr(user, "is_admin", False) or row.created_by_id == user.id)


def save_template(db: Session, task: Task, name: str, user) -> StepTemplate:
    name = (name or "").strip()
    if not name or len(name) > 100:
        raise HTTPException(400, "Geef het sjabloon een naam van hoogstens 100 tekens")
    if not task.steps:
        raise HTTPException(400, "Deze taak heeft geen stappen")
    if db.query(StepTemplate).filter(StepTemplate.name == name).first():
        raise HTTPException(400, "Er is al een sjabloon met deze naam")
    steps = []
    for s in task.steps:
        photo = _copy_photo(s.photo) if s.photo else None
        if photo:
            _claim_photo(photo)
        steps.append({"text": s.text, "icon": s.icon, "photo": photo, "timer_seconds": s.timer_seconds})
    row = StepTemplate(name=name, builtin=False, created_by_id=user.id, steps_json=json.dumps(steps))
    db.add(row)
    db.commit()
    return row


def rename_template(db: Session, row: StepTemplate, name: str) -> StepTemplate:
    name = (name or "").strip()
    if not name or len(name) > 100:
        raise HTTPException(400, "Geef het sjabloon een naam van hoogstens 100 tekens")
    if db.query(StepTemplate).filter(StepTemplate.name == name, StepTemplate.id != row.id).first():
        raise HTTPException(400, "Er is al een sjabloon met deze naam")
    row.name = name
    db.commit()
    return row


def delete_template(db: Session, row: StepTemplate) -> None:
    for step in json.loads(row.steps_json or "[]"):
        if step.get("photo"):
            delete_photo(step["photo"])
    db.delete(row)
    db.commit()


def apply_template(db: Session, task: Task, row: StepTemplate) -> Task:
    """Copies the template's steps into the task, photos too, so neither changes the other."""
    steps = []
    for step in json.loads(row.steps_json or "[]"):
        photo = _copy_photo(step["photo"]) if step.get("photo") else None
        steps.append({**step, "photo": photo, "icon": step.get("icon") if not photo else None})
    return set_steps(db, task, steps)


# --- moments and routines (REQ-BE-174, REQ-BE-175) ---------------------------------------------------


def check_moment(db: Session, person_id: int, data: dict, own_task_id: int | None = None) -> dict:
    kind = data.get("moment_kind") or "today"
    if kind not in guidance.MOMENT_KINDS:
        raise HTTPException(400, "Onbekend moment")
    out = {
        "moment_kind": kind,
        "moment_time": None,
        "moment_end": None,
        "moment_task_id": None,
        "moment_agenda_item_id": None,
        "moment_minutes": None,
    }
    if kind in ("at", "between", "ready_by"):
        if not guidance.valid_hm(data.get("moment_time")):
            raise HTTPException(400, "Kies een tijd")
        out["moment_time"] = data["moment_time"]
    if kind == "between":
        if not guidance.valid_hm(data.get("moment_end")) or data["moment_end"] <= data["moment_time"]:
            raise HTTPException(400, "De tweede tijd moet na de eerste liggen")
        out["moment_end"] = data["moment_end"]
    if kind == "after_task":
        other = db.get(Task, data.get("moment_task_id") or 0)
        if other is None or other.person_id != person_id or other.id == own_task_id:
            raise HTTPException(400, "Kies een andere taak van dezelfde persoon")
        out["moment_task_id"] = other.id
    if kind == "before_item":
        from app.models import AgendaItem

        item = db.get(AgendaItem, data.get("moment_agenda_item_id") or 0)
        if item is None or item.person_id != person_id or not item.start_time:
            raise HTTPException(400, "Kies een afspraak met een begintijd uit de agenda")
        minutes = data.get("moment_minutes")
        if minutes is None or not 0 <= int(minutes) <= 720:
            raise HTTPException(400, "Kies 0 tot 720 minuten")
        out["moment_agenda_item_id"] = item.id
        out["moment_minutes"] = int(minutes)
    return out


def routine_to_dict(db: Session, routine: Routine) -> dict:
    tasks = db.query(Task).filter(Task.routine_id == routine.id).order_by(Task.routine_position, Task.id).all()
    return {
        "id": routine.id,
        "person_id": routine.person_id,
        "name": routine.name,
        "moment_kind": routine.moment_kind,
        "moment_time": routine.moment_time,
        "moment_end": routine.moment_end,
        "moment_task_id": routine.moment_task_id,
        "moment_agenda_item_id": routine.moment_agenda_item_id,
        "moment_minutes": routine.moment_minutes,
        "task_ids": [t.id for t in tasks],
    }


def save_routine(db: Session, person_id: int, data: dict, routine: Routine | None = None) -> Routine:
    name = (data.get("name") or "").strip()
    if not name or len(name) > 100:
        raise HTTPException(400, "Geef de routine een naam van hoogstens 100 tekens")
    task_ids = [int(i) for i in data.get("task_ids") or []]
    if len(set(task_ids)) != len(task_ids):
        raise HTTPException(400, "Een taak staat twee keer in de routine")
    tasks = [db.get(Task, i) for i in task_ids]
    if any(t is None or t.person_id != person_id for t in tasks):
        raise HTTPException(400, "Een routine bevat alleen taken van deze persoon")
    for t in tasks:
        if t.routine_id is not None and (routine is None or t.routine_id != routine.id):
            raise HTTPException(400, f'"{t.title}" staat al in een andere routine')
    moment = check_moment(db, person_id, data)
    if moment["moment_kind"] == "after_task" and moment["moment_task_id"] in task_ids:
        raise HTTPException(400, "Een routine kan niet beginnen na een taak uit de routine zelf")
    if routine is None:
        routine = Routine(person_id=person_id, name=name)
        db.add(routine)
        db.flush()
    routine.name = name
    for key, value in moment.items():
        setattr(routine, key, value)
    for t in db.query(Task).filter(Task.routine_id == routine.id):
        t.routine_id = None
        t.routine_position = 0
    for position, t in enumerate(tasks):
        t.routine_id = routine.id
        t.routine_position = position
    db.commit()
    return routine


def delete_routine(db: Session, routine: Routine) -> None:
    for t in db.query(Task).filter(Task.routine_id == routine.id):
        t.routine_id = None
        t.routine_position = 0
    db.delete(routine)
    db.commit()
