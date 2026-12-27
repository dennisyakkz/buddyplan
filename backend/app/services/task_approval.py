"""Approval of reported tasks (REQ-BE-034..037) and the notifications about it (REQ-BE-102..104)."""

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import Person, Task, TaskApproval, TaskCompletion, TaskManager
from app.services import push

TZ = ZoneInfo("Europe/Amsterdam")

WAITING = "waiting"
APPROVED = "approved"
REJECTED = "rejected"

NO_APPROVER_MESSAGE = "Kies eerst een andere beheerder van de taken"


def _now() -> datetime:
    """Naive UTC, as SQLite gives datetimes back."""
    return datetime.now(UTC).replace(tzinfo=None)


# --- who approves (REQ-BE-034) --------------------------------------------------------------------


def approver_ids(db: Session, person_id: int) -> list[int]:
    """Task managers of the person other than the person themself, caregivers included (REQ-BE-026)."""
    person = db.get(Person, person_id)
    if person is None or not person.tasks_enabled:
        return []
    rows = (
        db.query(TaskManager.manager_person_id)
        .filter(TaskManager.owner_person_id == person_id, TaskManager.manager_person_id != person_id)
        .all()
    )
    from app.services.roles import extra_manager_ids

    ids = {r[0] for r in rows} | set(extra_manager_ids(db, person_id))  # REQ-BE-026
    ids.discard(person_id)
    return sorted(ids)


def is_approver(db: Session, person_id: int, user_id: int) -> bool:
    return user_id in approver_ids(db, person_id)


def approval_active(db: Session, person_id: int | None) -> bool:
    if person_id is None:
        return False
    person = db.get(Person, person_id)
    return bool(person and person.task_approval_required and approver_ids(db, person_id))


def active_person_ids(db: Session) -> set[int]:
    """People whose own and wall-tablet completions need approval; one query per person is fine here."""
    ids = [p.id for p in db.query(Person).filter(Person.task_approval_required.is_(True)).all()]
    return {pid for pid in ids if approver_ids(db, pid)}


def set_required(db: Session, person_id: int, enabled: bool) -> None:
    person = db.get(Person, person_id)
    if person is None:
        raise HTTPException(404, "Gebruiker niet gevonden")
    if enabled and not approver_ids(db, person_id):
        raise HTTPException(400, NO_APPROVER_MESSAGE)
    person.task_approval_required = enabled
    db.commit()
    if not enabled:
        complete_waiting(db, person_id=person_id)


def after_managers_changed(db: Session, person_id: int) -> None:
    """Without approvers, approval switches off and waiting occurrences count (REQ-BE-037)."""
    person = db.get(Person, person_id)
    if person is not None and person.task_approval_required and not approver_ids(db, person_id):
        person.task_approval_required = False
        db.commit()
        complete_waiting(db, person_id=person_id)


# --- reporting (REQ-BE-035) -----------------------------------------------------------------------


def needs_approval(db: Session, task: Task, user, wall_tablet: bool) -> bool:
    """The person themself and wall tablets need approval; approvers and administrators do not."""
    if not approval_active(db, task.person_id):
        return False
    return wall_tablet or user.id == task.person_id


def _completed(db: Session, task_id: int, day: date) -> bool:
    return (
        db.query(TaskCompletion)
        .filter(TaskCompletion.task_id == task_id, TaskCompletion.completion_date == day)
        .first()
        is not None
    )


def _mark_done(db: Session, task_id: int, day: date) -> None:
    if not _completed(db, task_id, day):
        db.add(TaskCompletion(task_id=task_id, completion_date=day))


def report(db: Session, task: Task, day: date, user, wall_tablet: bool) -> str:
    """Marks the occurrence done, or makes it wait for approval. Returns 'done' or 'waiting'."""
    if _completed(db, task.id, day):
        return "done"
    if not needs_approval(db, task, user, wall_tablet):
        _mark_done(db, task.id, day)
        db.commit()
        return "done"
    approval = _get(db, task.id, day)
    if approval is not None and approval.status == WAITING:
        return "waiting"  # nothing changes, no second notification
    if approval is None:
        approval = TaskApproval(task_id=task.id, completion_date=day)
        db.add(approval)
    approval.status = WAITING
    approval.reported_at = _now()
    approval.reported_by_id = None if wall_tablet else user.id
    approval.decided_at = None
    approval.decided_by_id = None
    db.commit()
    _notify_approvers(db, task, day)
    return "waiting"


def _get(db: Session, task_id: int, day: date) -> TaskApproval | None:
    return db.query(TaskApproval).filter(TaskApproval.task_id == task_id, TaskApproval.completion_date == day).first()


def _person_name(db: Session, person_id: int | None) -> str:
    person = db.get(Person, person_id) if person_id else None
    return person.name if person else "Iemand"


def notification_tag(task_id: int, day: date) -> str:
    return f"approval-{task_id}-{day.isoformat()}"


def _notify_approvers(db: Session, task: Task, day: date) -> None:
    """REQ-BE-102: every approver except the person themself."""
    person = _person_name(db, task.person_id)
    push.notify(
        db,
        [pid for pid in approver_ids(db, task.person_id) if pid != task.person_id],
        "Taak uitgevoerd",
        f'{person} heeft taak "{task.title}" uitgevoerd',
        {"type": "task_approval", "task_id": task.id, "date": day.isoformat()},
        notification_tag(task.id, day),
    )


# --- deciding (REQ-BE-036) ------------------------------------------------------------------------


def may_decide(db: Session, task: Task, user) -> bool:
    return bool(getattr(user, "is_admin", False)) or is_approver(db, task.person_id, user.id)


def decide(db: Session, task: Task, day: date, user, approve: bool) -> str:
    if not may_decide(db, task, user):
        raise HTTPException(403, "Geen rechten om deze taak te bevestigen of af te wijzen")
    approval = _get(db, task.id, day)
    if approval is None:
        raise HTTPException(404, "Deze taak wacht niet op bevestiging")
    if approval.status != WAITING:
        raise HTTPException(409, already_message(db, approval))
    approval.status = APPROVED if approve else REJECTED
    approval.decided_at = _now()
    approval.decided_by_id = user.id
    if approve:
        _mark_done(db, task.id, day)
    task.updated_at = _now()
    db.commit()

    verb = "bevestigd" if approve else "afgewezen"
    tag = notification_tag(task.id, day)
    data = {"type": "task_decided", "task_id": task.id, "date": day.isoformat()}
    # REQ-BE-104: replace the approval notification for the other approvers
    others = [pid for pid in approver_ids(db, task.person_id) if pid not in (user.id, task.person_id)]
    push.notify(db, others, f"Taak {verb}", f'{user.name} heeft taak "{task.title}" {verb}', data, tag)
    if not approve and task.person_id != user.id:
        # REQ-BE-103: tell the person
        push.notify(
            db,
            [task.person_id],
            "Taak afgewezen",
            f'{user.name} heeft taak "{task.title}" afgewezen',
            data,
            f"rejected-{task.id}-{day.isoformat()}",
        )
    return approval.status


def already_message(db: Session, approval: TaskApproval) -> str:
    if approval.decided_by_id is None:
        return "Deze taak is al automatisch afgevinkt"
    verb = "bevestigd" if approval.status == APPROVED else "afgewezen"
    return f"Deze taak is al {verb} door {_person_name(db, approval.decided_by_id)}"


def waiting_for(db: Session, user) -> list[dict]:
    """Occurrences waiting for this user's approval (REQ-BE-036, REQ-MOB-062)."""
    result = []
    rows = (
        db.query(TaskApproval, Task)
        .join(Task, Task.id == TaskApproval.task_id)
        .filter(TaskApproval.status == WAITING)
        .order_by(TaskApproval.reported_at)
        .all()
    )
    for approval, task in rows:
        if task.person_id is None or not is_approver(db, task.person_id, user.id):
            continue
        result.append(approval_to_dict(db, approval, task))
    return result


def approval_to_dict(db: Session, approval: TaskApproval, task: Task) -> dict:
    return {
        "task_id": task.id,
        "title": task.title,
        "icon": task.icon,
        "person_id": task.person_id,
        "person_name": _person_name(db, task.person_id),
        "date": approval.completion_date.isoformat(),
        "status": approval.status,
        "reported_at": _iso_utc(approval.reported_at),
        "message": None if approval.status == WAITING else already_message(db, approval),
    }


def get_approval(db: Session, task: Task, day: date, user) -> dict:
    """One occurrence for the approval screen (REQ-MOB-061)."""
    if not may_decide(db, task, user):
        raise HTTPException(403, "Geen rechten om deze taak te bevestigen of af te wijzen")
    approval = _get(db, task.id, day)
    if approval is None:
        raise HTTPException(404, "Deze taak wacht niet op bevestiging")
    return approval_to_dict(db, approval, task)


def _iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC).isoformat()


# --- automatic completion (REQ-BE-037) ------------------------------------------------------------


def last_midnight_utc(now: datetime | None = None) -> datetime:
    """The most recent midnight in Europe/Amsterdam, as naive UTC."""
    local = (now or datetime.now(UTC)).astimezone(TZ)
    midnight = datetime.combine(local.date(), time(0, 0), tzinfo=TZ)
    return midnight.astimezone(UTC).replace(tzinfo=None)


def complete_waiting(db: Session, *, person_id: int | None = None, before: datetime | None = None) -> int:
    """Marks waiting occurrences as done: of one person, or all reported before a moment."""
    query = db.query(TaskApproval, Task).join(Task, Task.id == TaskApproval.task_id)
    query = query.filter(TaskApproval.status == WAITING)
    if person_id is not None:
        query = query.filter(Task.person_id == person_id)
    if before is not None:
        query = query.filter(TaskApproval.reported_at < before)
    rows = query.all()
    for approval, task in rows:
        approval.status = APPROVED
        approval.decided_at = _now()
        approval.decided_by_id = None
        _mark_done(db, task.id, approval.completion_date)
        task.updated_at = _now()
    db.commit()
    for approval, task in rows:
        push.notify(
            db,
            [pid for pid in approver_ids(db, task.person_id) if pid != task.person_id],
            "Taak afgevinkt",
            f'Taak "{task.title}" is automatisch afgevinkt',
            {"type": "task_decided", "task_id": task.id, "date": approval.completion_date.isoformat()},
            notification_tag(task.id, approval.completion_date),
        )
    return len(rows)


def complete_waiting_before_midnight(db: Session, now: datetime | None = None) -> int:
    """The midnight job, also run at start-up to catch up (REQ-BE-037)."""
    return complete_waiting(db, before=last_midnight_utc(now))


# --- what clients see (REQ-BE-035) ----------------------------------------------------------------


def waiting_map(db: Session, start: date, end: date) -> dict[tuple[int, date], datetime]:
    rows = (
        db.query(TaskApproval)
        .filter(
            TaskApproval.status == WAITING,
            TaskApproval.completion_date >= start,
            TaskApproval.completion_date <= end,
        )
        .all()
    )
    return {(a.task_id, a.completion_date): a.reported_at for a in rows}


def occurrence_fields(task: Task, day: date, waiting: dict, active: set[int]) -> dict:
    reported_at = waiting.get((task.id, day))
    return {
        "waiting_for_approval": reported_at is not None,
        "reported_at": _iso_utc(reported_at),
        "needs_approval": task.person_id in active,
    }
