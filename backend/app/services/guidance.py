"""Task guidance (REQ-BE-174 .. 188): moments, routines, what is to be done now, acting on it, the
follow-up chain, 'Lukt niet', who gets the notifications and the support profiles.

All times here are naive local time (Europe/Amsterdam), as the moments are entered. `tick` runs from the
scheduler every half minute; everything else runs on a request.
"""

import hashlib
import json
import logging
import statistics
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import (
    AgendaItem,
    Announcement,
    AnnouncementResult,
    CaregiverAlert,
    DutyBlock,
    GuidanceConfig,
    Person,
    PersonGuidance,
    Routine,
    Task,
    TaskApproval,
    TaskCompletion,
    TaskDayOrder,
    TaskManager,
    TaskRun,
)
from app.services import push
from app.services.recurrence import occurs_on_date, times_on_date

logger = logging.getLogger(__name__)

TZ = ZoneInfo("Europe/Amsterdam")

MOMENT_KINDS = ("today", "at", "between", "ready_by", "after_task", "before_item")
PAUSE_AFTER = timedelta(minutes=30)  # REQ-BE-179
HELP_TIMEOUT = timedelta(minutes=15)  # REQ-BE-182
ANNOUNCE_LIFE = timedelta(minutes=5)  # REQ-BE-188
ANNOUNCE_WINDOW = timedelta(minutes=10)
END_OF_DAY = datetime.max

# REQ-BE-186
PROFILES: dict[str, dict] = {
    "veel_structuur": {
        "now_display": "full",
        "now_auto": True,
        "chooser": "system",
        "show_next": False,
        "chain_minutes": [5, 10, 15],
        "later_times": 1,
        "later_minutes": 5,
        "step_mode": "steps",
        "tone": "rustig",
    },
    "gemiddeld": {
        "now_display": "card",
        "now_auto": True,
        "chooser": "system",
        "show_next": True,
        "chain_minutes": [10, 20, 30],
        "later_times": 2,
        "later_minutes": 10,
        "step_mode": "steps",
        "tone": "rustig",
    },
    "zelfstandig": {
        "now_display": "card",
        "now_auto": False,
        "chooser": "resident",
        "show_next": True,
        "chain_minutes": [15, 30, 60],
        "later_times": 3,
        "later_minutes": 15,
        "step_mode": "explain",
        "tone": "direct",
    },
    "kind": {
        "now_display": "full",
        "now_auto": True,
        "chooser": "system",
        "show_next": True,
        "chain_minutes": [5, 10, 15],
        "later_times": 1,
        "later_minutes": 5,
        "step_mode": "steps",
        "tone": "speels",
    },
}
PROFILE_NAMES = {
    "veel_structuur": "Veel structuur",
    "gemiddeld": "Gemiddeld",
    "zelfstandig": "Zelfstandig",
    "kind": "Kind",
}
DEFAULT_PROFILE = "gemiddeld"


def _clock() -> datetime:  # replaced in tests
    return datetime.now(TZ).replace(tzinfo=None)


def local_now() -> datetime:
    return _clock()


def utc_to_local(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(TZ).replace(tzinfo=None)


def parse_hm(value: str | None) -> time | None:
    if not value:
        return None
    try:
        hours, minutes = value.split(":")
        return time(int(hours), int(minutes))
    except (ValueError, TypeError):
        return None


def valid_hm(value: str | None) -> bool:
    return parse_hm(value) is not None and len(value) == 5


def at_time(day: date, value: str | None) -> datetime | None:
    t = parse_hm(value)
    return datetime.combine(day, t) if t else None


# --- settings and profiles (REQ-BE-186) -----------------------------------------------------------


def settings_for(db: Session, person_id: int) -> PersonGuidance:
    """The person's settings; a person without any gets 'Gemiddeld'."""
    row = db.get(PersonGuidance, person_id)
    if row is None:
        row = PersonGuidance(person_id=person_id)
        apply_profile(row, DEFAULT_PROFILE)
        row.rest_start, row.rest_end = "22:00", "07:00"
        row.channel_dashboard = row.channel_phone = row.channel_echo = True
        row.receivers, row.signal = "managers", 0
        db.add(row)
        db.flush()
    return row


def apply_profile(row: PersonGuidance, profile: str) -> None:
    if profile not in PROFILES:
        raise HTTPException(400, "Onbekend ondersteuningsprofiel")
    values = PROFILES[profile]
    row.profile = profile
    for key, value in values.items():
        setattr(row, key, json.dumps(value) if key == "chain_minutes" else value)


def chain_minutes(row: PersonGuidance, task: Task | None = None) -> list[int]:
    raw = task.followup_minutes if task is not None and task.followup_minutes else row.chain_minutes
    try:
        values = [int(v) for v in json.loads(raw)]
    except (TypeError, ValueError):
        values = []
    return values if len(values) == 3 else list(PROFILES[DEFAULT_PROFILE]["chain_minutes"])


def settings_to_dict(row: PersonGuidance) -> dict:
    return {
        "profile": row.profile,
        "now_display": row.now_display,
        "now_auto": row.now_auto,
        "chooser": row.chooser,
        "show_next": row.show_next,
        "chain_minutes": chain_minutes(row),
        "later_times": row.later_times,
        "later_minutes": row.later_minutes,
        "step_mode": row.step_mode,
        "tone": row.tone,
        "rest_start": row.rest_start,
        "rest_end": row.rest_end,
        "channel_dashboard": row.channel_dashboard,
        "channel_phone": row.channel_phone,
        "channel_echo": row.channel_echo,
        "receivers": row.receivers,
    }


_SETTING_CHOICES = {
    "now_display": ("card", "full"),
    "chooser": ("system", "resident"),
    "step_mode": ("steps", "explain"),
    "tone": ("rustig", "direct", "speels"),
    "receivers": ("managers", "duty", "both"),
}


def update_settings(db: Session, person_id: int, data: dict) -> PersonGuidance:
    """A profile first sets everything to its values; the other fields given then change one by one."""
    row = settings_for(db, person_id)
    if data.get("profile") and data["profile"] != row.profile:
        apply_profile(row, data["profile"])
    for key, choices in _SETTING_CHOICES.items():
        if key in data and data[key] is not None:
            if data[key] not in choices:
                raise HTTPException(400, f"Ongeldige waarde voor {key}")
            setattr(row, key, data[key])
    for key in ("now_auto", "show_next", "channel_dashboard", "channel_phone", "channel_echo"):
        if key in data and data[key] is not None:
            setattr(row, key, bool(data[key]))
    if data.get("chain_minutes") is not None:
        row.chain_minutes = json.dumps(check_chain_minutes(data["chain_minutes"]))
    if data.get("later_times") is not None:
        if not 0 <= int(data["later_times"]) <= 10:
            raise HTTPException(400, "'Later' kan 0 tot 10 keer")
        row.later_times = int(data["later_times"])
    if data.get("later_minutes") is not None:
        if not 1 <= int(data["later_minutes"]) <= 120:
            raise HTTPException(400, "'Later' duurt 1 tot 120 minuten")
        row.later_minutes = int(data["later_minutes"])
    for key in ("rest_start", "rest_end"):
        if data.get(key) is not None:
            if not valid_hm(data[key]):
                raise HTTPException(400, "Rusttijden zijn tijden als 22:00")
            setattr(row, key, data[key])
    db.commit()
    return row


def check_chain_minutes(values) -> list[int]:
    try:
        values = [int(v) for v in values]
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, "Opvolging: drie aantallen minuten") from exc
    if len(values) != 3 or values[0] < 1 or not values[0] < values[1] < values[2] or values[2] > 240:
        raise HTTPException(400, "Opvolging: drie oplopende aantallen minuten, tot 240")
    return values


def get_config(db: Session) -> GuidanceConfig:
    cfg = db.query(GuidanceConfig).order_by(GuidanceConfig.id).first()
    if cfg is None:
        cfg = GuidanceConfig(spread="all", wait_minutes=5)
        db.add(cfg)
        db.flush()
    return cfg


def in_rest_time(row: PersonGuidance, moment: datetime) -> bool:
    start, end = parse_hm(row.rest_start), parse_hm(row.rest_end)
    if start is None or end is None or start == end:
        return False
    t = moment.time()
    if start < end:
        return start <= t < end
    return t >= start or t < end


# --- durations (REQ-BE-176) -----------------------------------------------------------------------


def learned_duration(db: Session, task: Task) -> int | None:
    """The median minutes from start to done of the last 10 completed occurrences, without outliers."""
    runs = (
        db.query(TaskRun)
        .filter(
            TaskRun.task_id == task.id,
            TaskRun.started_at.isnot(None),
            TaskRun.done_at.isnot(None),
            TaskRun.skipped.is_(False),
        )
        .order_by(TaskRun.run_date.desc(), TaskRun.id.desc())
        .limit(10)
        .all()
    )
    limit = 3 * (task.duration_estimate or 5)
    minutes = [(r.done_at - r.started_at).total_seconds() / 60 for r in runs]
    minutes = [m for m in minutes if 0 <= m <= limit]
    if len(minutes) < 3:
        return None
    return max(1, round(statistics.median(minutes)))


def duration(db: Session, task: Task) -> int:
    estimate = task.duration_estimate or 5
    if task.duration_pinned:
        return estimate
    return learned_duration(db, task) or estimate


# --- occurrences of a day (REQ-BE-174, REQ-BE-175, REQ-BE-177) -------------------------------------


@dataclass
class Occ:
    task: Task
    run: TaskRun | None
    done_at: datetime | None = None
    done: bool = False
    skipped: bool = False
    due_at: datetime | None = None  # None: not due today (yet)
    deadline: datetime | None = None  # when it should be done, for the order
    lapse_at: datetime | None = None  # 'Vervalt' (REQ-BE-178)
    routine_key: tuple = (1, 0, 0)
    day_order: int = 0
    state: str = "waiting"  # waiting | due | started | paused | blocked | done | skipped
    extra: dict = field(default_factory=dict)


def tasks_on(db: Session, person_id: int, day: date) -> list[Task]:
    tasks = db.query(Task).filter(Task.person_id == person_id).all()
    return [t for t in tasks if occurs_on_date(t.repeat_type, t.get_weekdays(), t.anchor_date, t.end_date, day)]


def _done_times(db: Session, task_ids: list[int], day: date) -> dict[int, datetime]:
    """Occurrences reported done (or waiting for approval) on day, with when."""
    out: dict[int, datetime] = {}
    if not task_ids:
        return out
    for c in db.query(TaskCompletion).filter(
        TaskCompletion.task_id.in_(task_ids), TaskCompletion.completion_date == day
    ):
        out[c.task_id] = utc_to_local(c.created_at) or datetime.combine(day, time())
    for a in db.query(TaskApproval).filter(
        TaskApproval.task_id.in_(task_ids), TaskApproval.completion_date == day, TaskApproval.status == "waiting"
    ):
        out.setdefault(a.task_id, utc_to_local(a.reported_at) or datetime.combine(day, time()))
    return out


def _agenda_start(db: Session, item_id: int | None, day: date) -> datetime | None:
    item = db.get(AgendaItem, item_id) if item_id else None
    if item is None:
        return None
    if not occurs_on_date(
        item.repeat_type, json.loads(item.repeat_weekdays or "[]"), item.anchor_date, item.end_date, day, item.last_date
    ):
        return None
    start, _end = times_on_date(item.start_time, item.end_time, item.anchor_date, item.last_date, day)
    return at_time(day, start)


def moment_times(
    db: Session, source, day: date, minutes: int, finished: dict[int, datetime]
) -> tuple[datetime | None, datetime | None, datetime | None]:
    """(due, deadline, lapse) of a moment on a task or routine (REQ-BE-174, REQ-BE-178)."""
    kind = source.moment_kind or "today"
    start_of_day = datetime.combine(day, time())
    if kind == "at":
        due = at_time(day, source.moment_time)
        if due is None:
            return start_of_day, None, None
        return due, None, due + timedelta(minutes=minutes)
    if kind == "between":
        due, end = at_time(day, source.moment_time), at_time(day, source.moment_end)
        return (due or start_of_day), end, end
    if kind == "ready_by":
        ready = at_time(day, source.moment_time)
        if ready is None:
            return start_of_day, None, None
        return ready - timedelta(minutes=minutes), ready, ready
    if kind == "after_task":
        other = db.get(Task, source.moment_task_id) if source.moment_task_id else None
        if other is None or not occurs_on_date(
            other.repeat_type, other.get_weekdays(), other.anchor_date, other.end_date, day
        ):
            return start_of_day, None, None
        return finished.get(other.id), None, None
    if kind == "before_item":
        start = _agenda_start(db, source.moment_agenda_item_id, day)
        if start is None:
            return None, None, None
        return start - timedelta(minutes=source.moment_minutes or 0), start, start
    return start_of_day, None, None


def occurrences(db: Session, person_id: int, day: date) -> list[Occ]:
    tasks = tasks_on(db, person_id, day)
    ids = [t.id for t in tasks]
    runs = (
        {r.task_id: r for r in db.query(TaskRun).filter(TaskRun.task_id.in_(ids), TaskRun.run_date == day)}
        if ids
        else {}
    )
    finished = _done_times(db, ids, day)
    for run in runs.values():
        # When guidance saw it done; a skipped one counts as finished for what comes after it. A
        # rejected report (REQ-BE-036) has no completion, so it is open again.
        if run.done_at is not None and (run.task_id in finished or run.skipped):
            finished[run.task_id] = run.done_at
    orders = (
        {
            o.task_id: o.sort_order
            for o in db.query(TaskDayOrder).filter(TaskDayOrder.task_id.in_(ids), TaskDayOrder.order_date == day)
        }
        if ids
        else {}
    )
    occs: list[Occ] = []
    for task in tasks:
        run = runs.get(task.id)
        occ = Occ(task=task, run=run, day_order=orders.get(task.id, task.sort_order or 0))
        occ.skipped = bool(run and run.skipped)
        occ.done = task.id in finished and not occ.skipped
        occ.done_at = finished.get(task.id)
        if task.routine_id is None:
            occ.due_at, occ.deadline, occ.lapse_at = moment_times(db, task, day, duration(db, task), finished)
        occs.append(occ)

    # REQ-BE-175: the first task of a routine is due at its moment, each next one when the one before is done
    by_routine: dict[int, list[Occ]] = {}
    for occ in occs:
        if occ.task.routine_id is not None:
            by_routine.setdefault(occ.task.routine_id, []).append(occ)
    for routine_id, members in by_routine.items():
        routine = db.get(Routine, routine_id)
        members.sort(key=lambda o: (o.task.routine_position, o.task.id))
        total = sum(duration(db, o.task) for o in members)
        if routine is None:
            due, deadline, lapse = datetime.combine(day, time()), None, None
        else:
            due, deadline, lapse = moment_times(db, routine, day, total, finished)
        previous_end = due
        for index, occ in enumerate(members):
            occ.routine_key = (0, routine_id, index)
            occ.due_at = previous_end if index else due
            occ.deadline = deadline
            occ.lapse_at = lapse if index == 0 else None
            if occ.done or occ.skipped:
                previous_end = occ.done_at or previous_end
            else:
                previous_end = None

    for occ in occs:
        occ.state = _state(occ, day)
    return occs


def _state(occ: Occ, day: date) -> str:
    run = occ.run
    if occ.skipped:
        return "skipped"
    if occ.done:
        return "done"
    if run is not None and run.done_at is not None:
        return "due"  # reported done, but the report was rejected (REQ-BE-036): open again
    if run is not None and run.cant in ("waiting", "coming"):
        return "blocked"
    if run is not None and run.started_at is not None:
        return "paused" if run.paused else "started"
    if run is not None and run.cant in ("offered", "helping"):
        return "started"  # the person said 'Lukt niet' on it and is being helped
    return "due" if occ.due_at is not None else "waiting"


def _is_due(occ: Occ, moment: datetime) -> bool:
    if occ.state not in ("due", "paused"):
        return False
    if occ.due_at is None or occ.due_at > moment:
        return False
    return not (occ.run is not None and occ.run.not_before is not None and occ.run.not_before > moment)


def _in_appointment(db: Session, person_id: int, moment: datetime) -> bool:
    day = moment.date()
    for item in db.query(AgendaItem).filter(AgendaItem.person_id == person_id):
        if not occurs_on_date(
            item.repeat_type,
            json.loads(item.repeat_weekdays or "[]"),
            item.anchor_date,
            item.end_date,
            day,
            item.last_date,
        ):
            continue
        start, end = times_on_date(item.start_time, item.end_time, item.anchor_date, item.last_date, day)
        s, e = at_time(day, start), at_time(day, end)
        if s is not None and e is not None and s <= moment < e:
            return True
    return False


def good_moment(db: Session, settings: PersonGuidance, task: Task, moment: datetime, appointment: bool) -> bool:
    """REQ-BE-177 step 2, apart from 'another one started', which the caller sees."""
    if appointment:
        return False
    return task.quiet_hours or not in_rest_time(settings, moment)


def _order_key(occ: Occ) -> tuple:
    return (
        occ.deadline or END_OF_DAY,
        occ.routine_key,
        # a moment with a time before 'Vandaag', which has none
        occ.due_at is None or occ.due_at.time() == time(),
        occ.due_at or END_OF_DAY,
        occ.day_order,
        occ.task.id,
    )


@dataclass
class PersonNow:
    person_id: int
    now: Occ | None = None
    next: Occ | None = None
    choices: list[Occ] = field(default_factory=list)
    blocked: list[Occ] = field(default_factory=list)
    occs: list[Occ] = field(default_factory=list)


def person_now(db: Session, person_id: int, moment: datetime | None = None) -> PersonNow:
    """The person's 'now', 'next' and choices at moment (REQ-BE-177)."""
    moment = moment or local_now()
    settings = settings_for(db, person_id)
    occs = occurrences(db, person_id, moment.date())
    result = PersonNow(person_id=person_id, occs=occs)
    result.blocked = [o for o in occs if o.state == "blocked"]
    started = [o for o in occs if o.state == "started"]
    if started:  # it stays 'now' while the person works on it
        result.now = started[0]
        return result
    appointment = _in_appointment(db, person_id, moment)
    paused = [o for o in occs if o.state == "paused"]
    candidates = paused if paused else [o for o in occs if _is_due(o, moment)]
    candidates = [o for o in candidates if good_moment(db, settings, o.task, moment, appointment)]
    candidates.sort(key=_order_key)
    if not candidates:
        return result
    if settings.chooser == "resident" and not paused:
        picked = [o for o in candidates if o.run is not None and o.run.picked_at is not None]
        if picked:
            result.now = picked[0]
            rest = [o for o in candidates if o is not picked[0]]
            result.next = rest[0] if rest and settings.show_next else None
        else:
            result.choices = candidates[:3]
        return result
    result.now = candidates[0]
    if settings.show_next and len(candidates) > 1:
        result.next = candidates[1]
    return result


# --- runs and actions (REQ-BE-179, REQ-BE-182) -----------------------------------------------------


def get_run(db: Session, task: Task, day: date) -> TaskRun:
    run = db.query(TaskRun).filter(TaskRun.task_id == task.id, TaskRun.run_date == day).first()
    if run is None:
        run = TaskRun(
            task_id=task.id,
            run_date=day,
            current_step=0,
            paused=False,
            skipped=False,
            later_count=0,
            chain_step=0,
            chain_hurry=False,
            asking=False,
        )
        db.add(run)
        db.flush()
    return run


def _restart_chain(run: TaskRun) -> None:
    run.now_since = None
    run.chain_step = 0
    run.chain_hurry = False
    run.asking = False


def _complete(db: Session, task: Task, run: TaskRun, user, wall_tablet: bool, moment: datetime) -> str:
    from app.services import task_approval

    status = task_approval.report(db, task, run.run_date, user, wall_tablet=wall_tablet)
    run = db.get(TaskRun, run.id)
    run.done_at = moment
    run.paused = False
    run.cant = None
    run.asking = False
    db.commit()
    return status


def act(
    db: Session, task: Task, day: date, action: str, user, wall_tablet: bool, moment: datetime | None = None
) -> dict:
    """Carries out an action on an occurrence and says what became of it."""
    moment = moment or local_now()
    settings = settings_for(db, task.person_id)
    occs = {o.task.id: o for o in occurrences(db, task.person_id, day)}
    occ = occs.get(task.id)
    if occ is None:
        raise HTTPException(404, "Deze taak staat niet op deze dag")
    if occ.state in ("done", "skipped"):
        raise HTTPException(409, "Deze taak is al klaar")
    run = get_run(db, task, day)
    steps = list(task.steps)
    explain = (task.step_mode or settings.step_mode) == "explain"
    result: dict = {"status": "ok"}

    if action == "pick":
        if settings.chooser != "resident":
            raise HTTPException(400, "Kiezen staat niet aan voor deze persoon")
        for other in occs.values():
            if other.run is not None and other.run.picked_at is not None and other.task.id != task.id:
                other.run.picked_at = None
        run.picked_at = moment
        _restart_chain(run)
    elif action == "start":
        if not steps:
            raise HTTPException(400, "Deze taak heeft geen stappen")
        if run.started_at is None:
            run.started_at = moment
            run.current_step = 0
        run.paused = False
        run.step_started_at = moment
        run.asking = False
    elif action == "step":
        if not steps or explain:
            return {"status": _complete(db, task, run, user, wall_tablet, moment)}
        if run.started_at is None:
            raise HTTPException(400, "Start de taak eerst")
        if run.current_step >= len(steps) - 1:
            return {"status": _complete(db, task, run, user, wall_tablet, moment)}
        run.current_step += 1
        run.step_started_at = moment
        run.paused = False
    elif action == "done":
        if run.started_at is None and steps and not explain and run.cant is None:
            run.started_at = moment  # done straight away counts from now
        return {"status": _complete(db, task, run, user, wall_tablet, moment)}
    elif action == "later":
        if run.later_count >= settings.later_times:
            raise HTTPException(400, "'Later' kan niet meer")
        run.later_count += 1
        run.not_before = moment + timedelta(minutes=settings.later_minutes)
        run.picked_at = None
        _restart_chain(run)
        result["minutes"] = settings.later_minutes
    elif action == "busy":
        run.asking = False  # 'Ja, ik ben bezig': the chain waits for its next step
    elif action == "cant":
        run.cant = "offered"
        run.cant_at = moment
        run.asking = False
    elif action == "help":
        if run.cant != "offered":
            raise HTTPException(400, "Er is geen hulp aangeboden")
        run.cant = "helping"
        run.cant_at = moment
    elif action == "decline":
        if run.cant not in ("offered", "helping"):
            raise HTTPException(400, "Er is geen hulp aangeboden")
        _cant_to_caregivers(db, task, run, moment)
    else:
        raise HTTPException(400, "Onbekende actie")
    run.last_action_at = moment
    db.commit()
    return result


VOICE_STEP_ACTIONS = ("klaar", "volgende", "lukt_niet")


def voice_step(db: Session, user, wall_tablet: bool, action: str, person_id: int | None = None) -> dict:
    """'klaar', 'volgende' or 'lukt niet' said to the voice assistant, as the buttons (REQ-ECH-071)."""
    if action not in VOICE_STEP_ACTIONS:
        return {"error": "Onbekende actie; kies klaar, volgende of lukt_niet"}
    moment = local_now()
    visible = visible_person_ids(db, user, wall_tablet)
    if person_id is not None:
        if int(person_id) not in visible:
            return {"error": "Deze persoon kan ik hier niet zien"}
        visible = [int(person_id)]
    busy = []
    for pid in visible:
        occ = person_now(db, pid, moment).now
        if occ is not None:
            busy.append((pid, occ))
    db.commit()
    if not busy:
        return {"error": "Er is nu geen taak om af te ronden"}
    if len(busy) > 1:
        names = {pid: db.get(Person, pid).name for pid, _ in busy}
        return {
            "error": "Meerdere personen hebben nu een taak; vraag voor wie het is en geef person_id mee",
            "persons": [{"person_id": pid, "name": names[pid], "task": occ.task.title} for pid, occ in busy],
        }
    pid, occ = busy[0]
    task, run = occ.task, occ.run
    steps = list(task.steps)
    settings = settings_for(db, pid)
    explain = (task.step_mode or settings.step_mode) == "explain"
    if action == "lukt_niet":
        name = "cant"
    elif steps and not explain and run is not None and run.started_at is not None:
        name = "step"
    elif steps and not explain and action == "volgende":
        name = "start"
    else:
        name = "done"
    try:
        result = act(db, task, occ.due_at.date() if occ.due_at else moment.date(), name, user, wall_tablet, moment)
    except HTTPException as exc:
        db.rollback()
        return {"error": exc.detail}
    out = {"task": task.title, "action": name, "status": result.get("status")}
    run = get_run(db, task, moment.date())
    if name in ("start", "step") and result.get("status") == "ok" and run.current_step is not None:
        out["step"] = {"number": run.current_step + 1, "of": len(steps), "text": steps[run.current_step].text}
    if name == "cant":
        out["instruction"] = "Vraag of je mag helpen."
    return out


# --- receivers and notifications (REQ-BE-183 .. 185) -----------------------------------------------


def on_duty(db: Session, person_id: int, moment: datetime) -> list[int]:
    t = moment.time()
    today, yesterday = moment.weekday(), (moment.weekday() - 1) % 7
    out = []
    for block in db.query(DutyBlock).filter(DutyBlock.person_id == person_id).order_by(DutyBlock.id):
        start, end = parse_hm(block.start_time), parse_hm(block.end_time)
        if start is None or end is None:
            continue
        if start < end:
            hit = block.weekday == today and start <= t < end
        else:  # past midnight
            hit = (block.weekday == today and t >= start) or (block.weekday == yesterday and t < end)
        if hit and block.caregiver_id not in out:
            out.append(block.caregiver_id)
    return out


def task_manager_ids(db: Session, person_id: int) -> list[int]:
    rows = db.query(TaskManager.manager_person_id).filter(
        TaskManager.owner_person_id == person_id, TaskManager.manager_person_id != person_id
    )
    from app.services.roles import extra_manager_ids

    return sorted(({r[0] for r in rows} | set(extra_manager_ids(db, person_id))) - {person_id})


def receivers(db: Session, person_id: int, moment: datetime) -> list[int]:
    settings = settings_for(db, person_id)
    ids: list[int] = []
    if settings.receivers in ("managers", "both"):
        ids += task_manager_ids(db, person_id)
    if settings.receivers in ("duty", "both"):
        ids += [i for i in on_duty(db, person_id, moment) if i != person_id]
    ids = sorted(dict.fromkeys(ids))
    if not ids:
        ids = sorted(p.id for p in db.query(Person).filter(Person.is_admin.is_(True)))
    return ids


def _alert_subject(db: Session, alert: CaregiverAlert) -> tuple[Task, Person] | None:
    """The task and person of an alert, or None when the person was deleted meanwhile."""
    run = db.get(TaskRun, alert.run_id)
    task = db.get(Task, run.task_id) if run is not None else None
    person = db.get(Person, task.person_id) if task is not None and task.person_id else None
    return (task, person) if person is not None else None


def _alert_texts(db: Session, alert: CaregiverAlert) -> tuple[str, str]:
    task, person = _alert_subject(db, alert)
    if alert.kind == "cant":
        return "Taak lukt niet", f"{person.name} geeft aan dat {task.title} niet lukt"
    return "Taak nog niet gedaan", f"{person.name} heeft {task.title} nog niet gedaan"


def alert_tag(alert: CaregiverAlert) -> str:
    return f"guidance-alert-{alert.id}"


def _send_alert(db: Session, alert: CaregiverAlert, person_ids: list[int]) -> None:
    title, body = _alert_texts(db, alert)
    push.notify(
        db,
        person_ids,
        title,
        body,
        {"type": "guidance_alert", "alert_id": alert.id, "kind": alert.kind},
        alert_tag(alert),
    )


def raise_alert(db: Session, run: TaskRun, kind: str, moment: datetime) -> CaregiverAlert:
    task = db.get(Task, run.task_id)
    ids = receivers(db, task.person_id, moment)
    cfg = get_config(db)
    settings = settings_for(db, task.person_id)
    if cfg.spread == "round_robin" and len(ids) > 1:
        start = 0
        if settings.last_receiver_id in ids:
            start = (ids.index(settings.last_receiver_id) + 1) % len(ids)
        ids = ids[start:] + ids[:start]
    alert = CaregiverAlert(
        run_id=run.id,
        kind=kind,
        receivers_json=json.dumps(ids),
        turn=0,
        to_all=cfg.spread != "round_robin" or len(ids) <= 1,
        turn_at=moment,
        opened=False,
    )
    db.add(alert)
    db.flush()
    if alert.to_all:
        _send_alert(db, alert, ids)
    elif ids:
        settings.last_receiver_id = ids[0]
        _send_alert(db, alert, ids[:1])
    db.commit()
    return alert


def alert_receivers(alert: CaregiverAlert) -> list[int]:
    try:
        return [int(i) for i in json.loads(alert.receivers_json or "[]")]
    except (TypeError, ValueError):
        return []


def alert_reached(alert: CaregiverAlert) -> list[int]:
    ids = alert_receivers(alert)
    return ids if alert.to_all else ids[: alert.turn + 1]


def _advance_alert(db: Session, alert: CaregiverAlert, moment: datetime) -> None:
    """'Om de beurt': the next receiver after the waiting time; after all, everyone at once (REQ-BE-184)."""
    if alert.to_all or alert.answer or alert.opened:
        return
    if _alert_subject(db, alert) is None:
        alert.to_all = True  # nobody left to remind about
        db.commit()
        return
    cfg = get_config(db)
    if alert.turn_at and moment < alert.turn_at + timedelta(minutes=cfg.wait_minutes):
        return
    ids = alert_receivers(alert)
    alert.turn += 1
    alert.turn_at = moment
    if alert.turn >= len(ids):
        alert.to_all = True
        _send_alert(db, alert, ids)
    else:
        run = db.get(TaskRun, alert.run_id)
        task = db.get(Task, run.task_id)
        settings_for(db, task.person_id).last_receiver_id = ids[alert.turn]
        _send_alert(db, alert, [ids[alert.turn]])
    db.commit()


def _cant_to_caregivers(db: Session, task: Task, run: TaskRun, moment: datetime) -> None:
    run.cant = "waiting"
    run.cant_at = moment
    run.started_at = run.started_at  # the step where it stopped is kept
    _restart_chain(run)
    db.flush()
    raise_alert(db, run, "cant", moment)


def may_answer(db: Session, alert: CaregiverAlert, user) -> bool:
    if _alert_subject(db, alert) is None:
        return False
    return bool(getattr(user, "is_admin", False)) or user.id in alert_reached(alert)


def answer_alert(
    db: Session, alert: CaregiverAlert, user, answer: str, again_at: str | None, moment: datetime | None = None
) -> dict:
    """REQ-BE-182: the first answer counts; the others' notifications are replaced."""
    moment = moment or local_now()
    if alert.answer:
        by = db.get(Person, alert.answered_by_id) if alert.answered_by_id else None
        raise HTTPException(409, f"Al afgehandeld door {by.name if by else 'iemand anders'}")
    if answer not in ("later", "skip", "coming"):
        raise HTTPException(400, "Onbekend antwoord")
    run = db.get(TaskRun, alert.run_id)
    task = db.get(Task, run.task_id)
    if answer == "later":
        when = at_time(run.run_date, again_at)
        if when is None:
            raise HTTPException(400, "Kies een tijd")
        run.cant = None
        run.not_before = when
        run.paused = False
        run.picked_at = None
        _restart_chain(run)
    elif answer == "skip":
        run.skipped = True
        run.done_at = moment
        run.cant = None
    else:
        run.cant = "coming"
        run.helper_id = user.id
    alert.answer = answer
    alert.answered_by_id = user.id
    alert.answered_at = moment
    db.commit()
    others = [pid for pid in alert_reached(alert) if pid != user.id]
    labels = {"later": "later opnieuw", "skip": "vervalt vandaag", "coming": "komt helpen"}
    push.notify(
        db,
        others,
        "Al afgehandeld",
        f"{user.name}: {task.title} {labels[answer]}",
        {"type": "guidance_alert_done", "alert_id": alert.id},
        alert_tag(alert),
    )
    return {"ok": True}


def alert_dict(db: Session, alert: CaregiverAlert) -> dict:
    """An alert for the caregiver's answer screen; who answered it first, if anyone (REQ-MOB-081)."""
    title, body = _alert_texts(db, alert)
    task, person = _alert_subject(db, alert)
    by = db.get(Person, alert.answered_by_id) if alert.answered_by_id else None
    return {
        "id": alert.id,
        "kind": alert.kind,
        "title": title,
        "body": body,
        "person": person.name,
        "task": task.title,
        "answer": alert.answer,
        "answered_by": (by.name if by else "iemand anders") if alert.answer else None,
    }


def open_alerts(db: Session, user) -> list[dict]:
    out = []
    for alert in db.query(CaregiverAlert).filter(CaregiverAlert.answer.is_(None)).order_by(CaregiverAlert.id.desc()):
        if user.id not in alert_reached(alert) or _alert_subject(db, alert) is None:
            continue
        out.append(alert_dict(db, alert))
    return out


# --- texts in the profile's tone (REQ-BE-186, REQ-ECH-070) -------------------------------------------


def _mid(title: str) -> str:
    return title[:1].lower() + title[1:] if title[:2] != title[:2].upper() else title


TEXTS = {
    "now": {
        "rustig": "{name}, het is tijd voor {task}.",
        "direct": "{Task}, nu.",
        "speels": "Hé {name}! Tijd voor {task}!",
    },
    "reminder": {
        "rustig": "{name}, denk je nog aan {task}?",
        "direct": "Niet vergeten: {task}.",
        "speels": "Psst, {name}! {Task} wacht nog op je.",
    },
    "question": {
        "rustig": "{name}, lukt het met {task}?",
        "direct": "Lukt {task}?",
        "speels": "Hoe gaat het met {task}, {name}?",
    },
}


def spoken_text(kind: str, tone: str, name: str, title: str) -> str:
    template = TEXTS[kind].get(tone) or TEXTS[kind]["rustig"]
    return template.format(name=name, task=_mid(title), Task=title)


def _signal(db: Session, task: Task, run: TaskRun, kind: str, moment: datetime) -> None:
    """A 'now', reminder or question to the person on each channel switched on (REQ-BE-181)."""
    settings = settings_for(db, task.person_id)
    person = db.get(Person, task.person_id)
    text = spoken_text(kind, settings.tone, person.name, task.title)
    if settings.channel_dashboard:
        settings.signal = (settings.signal or 0) + 1
    if settings.channel_echo:
        db.add(
            Announcement(
                run_id=run.id,
                person_id=person.id,
                kind=kind,
                text=text,
                priority="alarm" if task.quiet_hours else "normal",
                created_at=moment,
                expires_at=moment + ANNOUNCE_LIFE,
                chain_step=run.chain_step,
            )
        )
    db.commit()
    if settings.channel_phone and person.can_login:
        # REQ-MOB-080: '<taak>' with 'Het is tijd voor <taak>.'; the question in the profile's tone
        body = text if kind == "question" else f"Het is tijd voor {_mid(task.title)}."
        push.notify(
            db,
            [person.id],
            task.title,
            body,
            {"type": "guidance", "task_id": task.id, "date": run.run_date.isoformat(), "kind": kind},
            f"guidance-{person.id}",
        )


# --- the scheduler's tick ---------------------------------------------------------------------------


def tick(db: Session, moment: datetime | None = None) -> None:
    """Timers, pauses, 'Vervalt', help that ran out, the follow-up chain and 'Om de beurt'."""
    moment = moment or local_now()
    for person in db.query(Person).filter(Person.tasks_enabled.is_(True)).all():
        try:
            tick_person(db, person.id, moment)
        except Exception:
            logger.exception("Task guidance failed for person %s", person.id)
            db.rollback()
    for alert in (
        db.query(CaregiverAlert).filter(CaregiverAlert.answer.is_(None), CaregiverAlert.to_all.is_(False)).all()
    ):
        _advance_alert(db, alert, moment)


def tick_person(db: Session, person_id: int, moment: datetime) -> None:
    day = moment.date()
    for occ in occurrences(db, person_id, day):
        run, task = occ.run, occ.task
        if occ.state == "started" and run is not None and run.started_at is not None:
            steps = list(task.steps)
            step = steps[run.current_step] if run.current_step < len(steps) else None
            if step is not None and step.timer_seconds and run.step_started_at is not None:
                ends = run.step_started_at + timedelta(seconds=step.timer_seconds)
                if moment >= ends:  # REQ-BE-179: a timer step is done by itself
                    if run.current_step >= len(steps) - 1:
                        _complete(db, task, run, None, True, moment)
                    else:
                        run.current_step += 1
                        run.step_started_at = ends
                        run.last_action_at = ends
                        db.commit()
                    continue
                if moment < ends:
                    continue
            if run.last_action_at is not None and moment >= run.last_action_at + PAUSE_AFTER:
                run.paused = True
                _restart_chain(run)
                db.commit()
        if run is not None and run.cant in ("offered", "helping") and run.cant_at is not None:
            if moment >= run.cant_at + HELP_TIMEOUT:
                _cant_to_caregivers(db, task, run, moment)
        if occ.state in ("due", "waiting") and task.missed == "lapse" and occ.lapse_at is not None:
            if moment >= occ.lapse_at and (run is None or run.started_at is None):
                run = get_run(db, task, day)
                run.skipped = True
                run.done_at = moment
                db.commit()

    state = person_now(db, person_id, moment)
    target = state.now or (state.choices[0] if state.choices else None)
    current = target.task.id if target is not None else None
    for occ in state.occs:  # one that is no longer 'now' starts its chain over when it is again
        if occ.run is not None and occ.run.now_since is not None and occ.task.id != current:
            _restart_chain(occ.run)
    db.commit()
    if target is None or target.state == "started" and target.run is not None and target.run.started_at is not None:
        return
    run = get_run(db, target.task, day)
    if run.now_since is None:
        run.now_since = moment
        run.chain_step = 0
        db.commit()
        _signal(db, target.task, run, "now", moment)
        return
    if not target.task.followup_enabled or run.chain_step >= 3 or run.cant is not None:
        return
    settings = settings_for(db, person_id)
    minutes = chain_minutes(settings, target.task)
    if not run.chain_hurry and moment < run.now_since + timedelta(minutes=minutes[run.chain_step]):
        return
    run.chain_hurry = False
    run.chain_step += 1
    if run.chain_step == 1:
        db.commit()
        _signal(db, target.task, run, "reminder", moment)
    elif run.chain_step == 2:
        run.asking = True
        db.commit()
        _signal(db, target.task, run, "question", moment)
    else:
        run.asking = False
        db.commit()
        raise_alert(db, run, "not_done", moment)


# --- what devices get (REQ-BE-187) -----------------------------------------------------------------


def visible_person_ids(db: Session, user, wall_tablet: bool) -> list[int]:
    persons = db.query(Person).filter(Person.tasks_enabled.is_(True)).order_by(Person.sort_order, Person.id).all()
    if wall_tablet or getattr(user, "is_admin", False):
        return [p.id for p in persons]
    managed = {r[0] for r in db.query(TaskManager.owner_person_id).filter(TaskManager.manager_person_id == user.id)}
    from app.services import roles

    if roles.role_of(user) == roles.CAREGIVER:  # REQ-BE-026
        managed |= set(roles.supported_ids(db))
    return [p.id for p in persons if p.id == user.id or p.id in managed]


def _photo_url(name: str | None) -> str | None:
    return f"/api/step-photos/{name}" if name else None


def step_to_dict(step) -> dict:
    return {
        "id": step.id,
        "text": step.text,
        "icon": step.icon,
        "photo_url": _photo_url(step.photo),
        "timer_seconds": step.timer_seconds,
    }


def _occ_dict(db: Session, occ: Occ, settings: PersonGuidance) -> dict:
    task, run = occ.task, occ.run
    steps = list(task.steps)
    later_left = max(0, settings.later_times - (run.later_count if run else 0))
    helper = db.get(Person, run.helper_id) if run is not None and run.helper_id else None
    return {
        "task_id": task.id,
        "date": occ.due_at.date().isoformat() if occ.due_at else None,
        "title": task.title,
        "icon": task.icon,
        "state": occ.state,
        "step_mode": task.step_mode or settings.step_mode if steps else None,
        "steps": [step_to_dict(s) for s in steps],
        "current_step": run.current_step if run is not None and run.started_at is not None else None,
        "step_started_at": run.step_started_at.isoformat() if run is not None and run.step_started_at else None,
        "due_at": occ.due_at.isoformat() if occ.due_at else None,
        "deadline": occ.deadline.isoformat() if occ.deadline else None,
        "later_allowed": later_left > 0,
        "later_minutes": settings.later_minutes,
        "asking": bool(run and run.asking),
        "cant": run.cant if run is not None else None,
        "helper": helper.name if helper else None,
    }


def device_view(db: Session, user, wall_tablet: bool, moment: datetime | None = None) -> dict:
    moment = moment or local_now()
    persons = []
    for person_id in visible_person_ids(db, user, wall_tablet):
        person = db.get(Person, person_id)
        settings = settings_for(db, person_id)
        state = person_now(db, person_id, moment)
        for occ in [state.now, state.next, *state.choices, *state.blocked]:
            if occ is not None and occ.due_at is None:
                occ.due_at = datetime.combine(moment.date(), time())
        persons.append(
            {
                "person_id": person_id,
                "name": person.name,
                "now": _occ_dict(db, state.now, settings) if state.now else None,
                "next": _occ_dict(db, state.next, settings) if state.next else None,
                "choices": [_occ_dict(db, o, settings) for o in state.choices],
                "coming": [
                    _occ_dict(db, o, settings) for o in state.blocked if o.run is not None and o.run.cant == "coming"
                ],
                "settings": {
                    "now_display": settings.now_display,
                    "now_auto": settings.now_auto,
                    "chooser": settings.chooser,
                    "show_next": settings.show_next,
                    "tone": settings.tone,
                },
                "signal": settings.signal or 0,
            }
        )
    db.commit()
    body = {"date": moment.date().isoformat(), "me": getattr(user, "id", None), "persons": persons}
    body["revision"] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]
    return body


# --- announcements for Echo Shows (REQ-BE-188) -------------------------------------------------------


def pending_announcements(
    db: Session, device_id: str, person_ids: list[int], moment: datetime | None = None
) -> list[Announcement]:
    """Those of the last 10 minutes this device has not had; they count as handed out from now on."""
    moment = moment or local_now()
    if not person_ids:
        return []
    had = {r[0] for r in db.query(AnnouncementResult.announcement_id).filter(AnnouncementResult.device_id == device_id)}
    rows = (
        db.query(Announcement)
        .filter(
            Announcement.person_id.in_(person_ids),
            Announcement.created_at >= moment - ANNOUNCE_WINDOW,
            Announcement.expires_at > moment,
        )
        .order_by(Announcement.id)
        .all()
    )
    rows = [a for a in rows if a.id not in had]
    for a in rows:
        db.add(AnnouncementResult(announcement_id=a.id, device_id=device_id))
    db.commit()
    return rows


RESULT_STATUSES = ("played", "dropped", "expired", "refused")


def record_result(db: Session, announcement: Announcement, device_id: str, status: str, reason: str | None) -> None:
    if status not in RESULT_STATUSES:
        raise HTTPException(400, "Onbekende status")
    row = (
        db.query(AnnouncementResult)
        .filter(AnnouncementResult.announcement_id == announcement.id, AnnouncementResult.device_id == device_id)
        .first()
    )
    if row is None:
        row = AnnouncementResult(announcement_id=announcement.id, device_id=device_id)
        db.add(row)
    row.status = status
    row.reason = (reason or "")[:30] or None
    db.commit()
    if announcement.kind != "reminder":
        return
    results = db.query(AnnouncementResult).filter(AnnouncementResult.announcement_id == announcement.id).all()
    if any(r.status == "played" or r.status is None for r in results):
        return
    run = db.get(TaskRun, announcement.run_id)
    if run is not None and run.chain_step == announcement.chain_step and run.now_since is not None:
        run.chain_hurry = True  # REQ-BE-181: not delivered, the chain goes on at once
        db.commit()


def purge_announcements(db: Session, moment: datetime | None = None) -> None:
    moment = moment or local_now()
    db.query(Announcement).filter(Announcement.created_at < moment - timedelta(days=1)).delete()
    db.commit()
