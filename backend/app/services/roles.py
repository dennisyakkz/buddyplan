"""Roles of people (REQ-BE-025 .. 027).

Every caregiver counts as task manager, agenda manager and approver of every supported person
(REQ-BE-026), on top of the lists in task_managers and agenda_managers, which keep working for
caregivers and others.
"""

from sqlalchemy.orm import Session

from app.models import Person

CAREGIVER = "caregiver"
SUPPORTED = "supported"
OTHER = "other"
ROLES = (CAREGIVER, SUPPORTED, OTHER)
LABELS = {CAREGIVER: "Ouder / begeleider", SUPPORTED: "Kind / cliënt", OTHER: "Overig"}
BAD_ROLE = "Kies een rol: Ouder / begeleider, Kind / cliënt of Overig"


def role_of(person) -> str:
    role = getattr(person, "role", None)
    return role if role in ROLES else OTHER


def caregiver_ids(db: Session) -> list[int]:
    return sorted(r[0] for r in db.query(Person.id).filter(Person.role == CAREGIVER))


def supported_ids(db: Session) -> list[int]:
    return sorted(r[0] for r in db.query(Person.id).filter(Person.role == SUPPORTED))


def is_supported(db: Session, person_id: int | None) -> bool:
    if person_id is None:
        return False
    person = db.get(Person, person_id)
    return person is not None and role_of(person) == SUPPORTED


def caregiver_manages(db: Session, owner_person_id: int, manager_person_id: int) -> bool:
    """REQ-BE-026: a caregiver manages every supported person."""
    owner = db.get(Person, owner_person_id)
    manager = db.get(Person, manager_person_id)
    return bool(owner and manager and role_of(owner) == SUPPORTED and role_of(manager) == CAREGIVER)


def extra_manager_ids(db: Session, person_id: int) -> list[int]:
    """The caregivers who manage this person because of the roles, besides the lists."""
    return caregiver_ids(db) if is_supported(db, person_id) else []


def set_role(db: Session, person: Person, role: str) -> None:
    """Sets the role; a supported person always has tasks (REQ-BE-026). Approval settings that lose
    their last approver switch off (REQ-BE-037)."""
    from app.services import task_approval

    if role not in ROLES:
        raise ValueError(BAD_ROLE)
    changed = role_of(person) != role
    person.role = role
    if role == SUPPORTED:
        person.tasks_enabled = True
    db.commit()
    if changed:
        for pid in supported_ids(db) + [person.id]:
            task_approval.after_managers_changed(db, pid)
