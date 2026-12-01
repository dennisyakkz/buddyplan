"""REQ-BE-034..037: completing a task that needs approval. Push is replaced by a recorder."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest

from app.database import SessionLocal
from app.models import TaskApproval
from app.services import push, task_approval

TODAY = date.today().isoformat()


@pytest.fixture
def sent(monkeypatch):
    """Every notification task_approval asks for: (person_ids, title, body, data, tag)."""
    calls = []

    def record(db, person_ids, title, body, data=None, tag=None):
        calls.append((sorted(person_ids), title, body, data or {}, tag))

    monkeypatch.setattr(push, "notify", record)
    return calls


def tablet_headers(client, person):
    response = client.post(
        "/api/auth/login",
        json={
            "username": person["username"],
            "password": "geheim-123",
            "device_id": f"tablet-{uuid.uuid4()}",
            "device_type": "dashboard",
        },
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def set_managers(client, admin_headers, child, manager_ids, approval=None):
    body = {"tasks_enabled": True, "manager_ids": manager_ids}
    if approval is not None:
        body["approval_required"] = approval
    return client.put(f"/api/admin/users/{child['id']}/task-managers", headers=admin_headers, json=body)


@pytest.fixture
def family(client, admin_headers, make_user, sent):
    """A child who manages their own tasks, two parents as approvers, approval on, one task today."""
    child, child_headers = make_user("Kind")
    mum, mum_headers = make_user("Mama")
    dad, dad_headers = make_user("Papa")
    response = set_managers(client, admin_headers, child, [child["id"], mum["id"], dad["id"]], approval=True)
    assert response.status_code == 200, response.text
    assert response.json()["task_approval_required"] is True
    task = client.post(
        f"/api/tasks?person_id={child['id']}",
        headers=mum_headers,
        json={"title": "Tafel dekken", "anchor_date": TODAY, "repeat_type": "once"},
    ).json()
    return {
        "task": task,
        "child": child,
        "child_headers": child_headers,
        "mum": mum,
        "mum_headers": mum_headers,
        "dad": dad,
        "dad_headers": dad_headers,
    }


def complete(client, task, headers, day=TODAY):
    return client.post(f"/api/tasks/{task['id']}/complete?date={day}", headers=headers)


def task_state(client, f, headers=None):
    listed = client.get(f"/api/tasks?date={TODAY}&person_id={f['child']['id']}", headers=headers or f["mum_headers"])
    return next(t for t in listed.json() if t["id"] == f["task"]["id"])


def decide(client, f, headers, approve, day=TODAY):
    return client.post(
        f"/api/tasks/{f['task']['id']}/approval", headers=headers, json={"date": day, "approve": approve}
    )


# --- REQ-BE-034 -----------------------------------------------------------------------------------


def test_approval_needs_another_task_manager(client, admin_headers, make_user):
    child, _ = make_user("Alleen")
    parent, _ = make_user("Ouder")
    refused = set_managers(client, admin_headers, child, [child["id"]], approval=True)
    assert refused.status_code == 400
    assert refused.json()["detail"] == "Kies eerst een andere beheerder van de taken"
    detail = client.get(f"/api/admin/users/{child['id']}", headers=admin_headers).json()
    assert detail["task_approval_required"] is False

    allowed = set_managers(client, admin_headers, child, [child["id"], parent["id"]], approval=True)
    assert allowed.status_code == 200
    assert allowed.json()["task_approval_required"] is True
    # Saving without the field keeps the setting
    kept = set_managers(client, admin_headers, child, [child["id"], parent["id"]])
    assert kept.json()["task_approval_required"] is True


# --- REQ-BE-035 -----------------------------------------------------------------------------------


def test_owner_and_wall_tablet_completion_waits(client, family, sent):
    f = family
    response = complete(client, f["task"], f["child_headers"])
    assert response.json() == {"ok": True, "status": "waiting"}
    state = task_state(client, f)
    assert state["completed"] is False and state["waiting_for_approval"] is True
    assert state["reported_at"]

    # REQ-BE-102: both parents, not the child, with task id and date and a tag per occurrence
    assert len(sent) == 1
    person_ids, title, body, data, tag = sent[0]
    assert person_ids == sorted([f["mum"]["id"], f["dad"]["id"]])
    assert title == "Taak uitgevoerd"
    assert body == f'{f["child"]["name"]} heeft taak "Tafel dekken" uitgevoerd'
    assert data == {"type": "task_approval", "task_id": f["task"]["id"], "date": TODAY}
    assert tag == f"approval-{f['task']['id']}-{TODAY}"

    # Reporting again changes nothing and sends nothing
    assert complete(client, f["task"], f["child_headers"]).json()["status"] == "waiting"
    assert len(sent) == 1

    # A wall tablet also waits, whoever's account it uses
    task2 = client.post(
        f"/api/tasks?person_id={f['child']['id']}",
        headers=f["mum_headers"],
        json={"title": "Afwassen", "anchor_date": TODAY, "repeat_type": "once"},
    ).json()
    tablet = tablet_headers(client, f["mum"])
    assert complete(client, task2, tablet).json()["status"] == "waiting"


def test_waiting_shows_in_task_data(client, family):
    f = family
    complete(client, f["task"], f["child_headers"])
    mobile = client.get(
        f"/api/mobile/tasks?start={TODAY}&end={TODAY}&person_id={f['child']['id']}", headers=f["child_headers"]
    ).json()
    item = next(t for t in mobile if t["id"] == str(f["task"]["id"]))
    assert item["waiting_for_approval"] is True and item["completed"] is False and item["needs_approval"] is True

    todos = client.get("/api/dashboard", headers=f["mum_headers"]).json()["todo"]
    todo = next(t for t in todos if t["id"] == str(f["task"]["id"]))
    assert todo["waiting_for_approval"] is True and todo["needs_approval"] is True and todo["completed"] is False


def test_approver_completes_directly(client, family, admin_headers, sent):
    f = family
    assert complete(client, f["task"], f["mum_headers"]).json()["status"] == "done"
    assert task_state(client, f)["completed"] is True
    assert sent == []


def test_administrator_completes_directly(client, family, admin_headers, sent):
    f = family
    assert complete(client, f["task"], admin_headers).json()["status"] == "done"
    assert sent == []


def test_tasks_without_approval_complete_directly(client, admin_headers, make_user, sent):
    child, child_headers = make_user("Vrij")
    set_managers(client, admin_headers, child, [child["id"]])
    task = client.post(
        f"/api/tasks?person_id={child['id']}",
        headers=child_headers,
        json={"title": "Lezen", "anchor_date": TODAY, "repeat_type": "once"},
    ).json()
    response = complete(client, task, child_headers)
    assert response.json()["status"] == "done"
    listed = client.get(f"/api/tasks?date={TODAY}&person_id={child['id']}", headers=child_headers).json()
    item = next(t for t in listed if t["id"] == task["id"])
    assert item["needs_approval"] is False and item["waiting_for_approval"] is False


# --- REQ-BE-036 -----------------------------------------------------------------------------------


def test_approve_marks_done(client, family, sent):
    f = family
    complete(client, f["task"], f["child_headers"])
    response = decide(client, f, f["mum_headers"], True)
    assert response.json() == {"ok": True, "status": "approved"}
    state = task_state(client, f)
    assert state["completed"] is True and state["waiting_for_approval"] is False


def test_reject_reopens(client, family, sent):
    f = family
    complete(client, f["task"], f["child_headers"])
    assert decide(client, f, f["dad_headers"], False).json()["status"] == "rejected"
    state = task_state(client, f)
    assert state["completed"] is False and state["waiting_for_approval"] is False
    # It can be reported again, and waits again
    assert complete(client, f["task"], f["child_headers"]).json()["status"] == "waiting"
    assert decide(client, f, f["mum_headers"], True).status_code == 200


def test_only_approvers_decide(client, family, make_user, admin_headers):
    f = family
    complete(client, f["task"], f["child_headers"])
    _other, other_headers = make_user("Buurman")
    assert decide(client, f, other_headers, True).status_code == 403
    assert decide(client, f, f["child_headers"], True).status_code == 403
    assert client.get(f"/api/tasks/{f['task']['id']}/approval?date={TODAY}", headers=other_headers).status_code == 403
    # An administrator may decide
    assert decide(client, f, admin_headers, True).status_code == 200


def test_second_decision_reports_the_first(client, family):
    f = family
    complete(client, f["task"], f["child_headers"])
    decide(client, f, f["mum_headers"], True)
    second = decide(client, f, f["dad_headers"], False)
    assert second.status_code == 409
    assert second.json()["detail"] == f"Deze taak is al bevestigd door {f['mum']['name']}"
    assert task_state(client, f)["completed"] is True

    screen = client.get(f"/api/tasks/{f['task']['id']}/approval?date={TODAY}", headers=f["dad_headers"]).json()
    assert screen["status"] == "approved" and screen["message"] == second.json()["detail"]


def test_waiting_list_per_approver(client, family, make_user):
    f = family
    complete(client, f["task"], f["child_headers"])
    mine = [a for a in client.get("/api/task-approvals", headers=f["dad_headers"]).json()]
    item = next(a for a in mine if a["task_id"] == f["task"]["id"])
    assert item["person_name"] == f["child"]["name"] and item["date"] == TODAY and item["title"] == "Tafel dekken"
    assert item["reported_at"]
    child_list = client.get("/api/task-approvals", headers=f["child_headers"]).json()
    assert all(a["task_id"] != f["task"]["id"] for a in child_list)
    _other, other_headers = make_user("Buurvrouw")
    assert all(a["task_id"] != f["task"]["id"] for a in client.get("/api/task-approvals", headers=other_headers).json())

    decide(client, f, f["mum_headers"], True)
    after = client.get("/api/task-approvals", headers=f["dad_headers"]).json()
    assert all(a["task_id"] != f["task"]["id"] for a in after)


def test_decision_replaces_notification_for_other_approvers(client, family, sent):
    """REQ-BE-104 and REQ-BE-103."""
    f = family
    complete(client, f["task"], f["child_headers"])
    sent.clear()
    decide(client, f, f["mum_headers"], True)
    tag = f"approval-{f['task']['id']}-{TODAY}"
    assert sent == [
        (
            [f["dad"]["id"]],
            "Taak bevestigd",
            f'{f["mum"]["name"]} heeft taak "Tafel dekken" bevestigd',
            {"type": "task_decided", "task_id": f["task"]["id"], "date": TODAY},
            tag,
        )
    ]

    # A rejection replaces it for the other parent and tells the child
    task2 = client.post(
        f"/api/tasks?person_id={f['child']['id']}",
        headers=f["mum_headers"],
        json={"title": "Bed opmaken", "anchor_date": TODAY, "repeat_type": "once"},
    ).json()
    complete(client, task2, f["child_headers"])
    sent.clear()
    client.post(f"/api/tasks/{task2['id']}/approval", headers=f["dad_headers"], json={"date": TODAY, "approve": False})
    assert ([f["mum"]["id"]], "Taak afgewezen") == sent[0][:2]
    assert sent[1][0] == [f["child"]["id"]]
    assert sent[1][2] == f'{f["dad"]["name"]} heeft taak "Bed opmaken" afgewezen'


# --- REQ-BE-037 -----------------------------------------------------------------------------------


def _set_reported_at(task_id: int, when: datetime) -> None:
    db = SessionLocal()
    try:
        approval = db.query(TaskApproval).filter(TaskApproval.task_id == task_id).one()
        approval.reported_at = when.astimezone(UTC).replace(tzinfo=None)
        db.commit()
    finally:
        db.close()


def test_midnight_completes_waiting(client, family, sent):
    f = family
    complete(client, f["task"], f["child_headers"])
    now = datetime.now(UTC)
    midnight = task_approval.last_midnight_utc(now).replace(tzinfo=UTC)
    _set_reported_at(f["task"]["id"], midnight - timedelta(minutes=1))
    sent.clear()
    db = SessionLocal()
    try:
        assert task_approval.complete_waiting_before_midnight(db, now) >= 1
    finally:
        db.close()
    state = task_state(client, f)
    assert state["completed"] is True and state["waiting_for_approval"] is False
    note = next(s for s in sent if s[3]["task_id"] == f["task"]["id"])
    assert note[2] == 'Taak "Tafel dekken" is automatisch afgevinkt' and note[4].startswith("approval-")
    # The next 'already' message names the automatic completion
    assert decide(client, f, f["mum_headers"], True).json()["detail"] == "Deze taak is al automatisch afgevinkt"


def test_reports_after_midnight_keep_waiting(client, family):
    f = family
    complete(client, f["task"], f["child_headers"])
    now = datetime.now(UTC)
    midnight = task_approval.last_midnight_utc(now).replace(tzinfo=UTC)
    _set_reported_at(f["task"]["id"], midnight + timedelta(minutes=1))
    db = SessionLocal()
    try:
        task_approval.complete_waiting_before_midnight(db, now)
    finally:
        db.close()
    assert task_state(client, f)["waiting_for_approval"] is True


def test_startup_catches_up_missed_midnight(client, family):
    """The start-up run is the same job: a report from the day before is completed."""
    f = family
    complete(client, f["task"], f["child_headers"])
    _set_reported_at(f["task"]["id"], datetime.now(UTC) - timedelta(days=1, hours=1))
    db = SessionLocal()
    try:
        task_approval.complete_waiting_before_midnight(db)
    finally:
        db.close()
    assert task_state(client, f)["completed"] is True


def test_last_midnight_follows_amsterdam_time():
    # 22:30 UTC on 1 December is 23:30 in Amsterdam: midnight was 1 December 00:00 local = 30 Nov 23:00 UTC
    assert task_approval.last_midnight_utc(datetime(2026, 12, 1, 22, 30, tzinfo=UTC)) == datetime(2026, 11, 30, 23, 0)
    # 23:30 UTC is already 2 December in Amsterdam
    assert task_approval.last_midnight_utc(datetime(2026, 12, 1, 23, 30, tzinfo=UTC)) == datetime(2026, 12, 1, 23, 0)


def test_switching_off_completes_waiting(client, family, admin_headers):
    f = family
    complete(client, f["task"], f["child_headers"])
    ids = [f["child"]["id"], f["mum"]["id"], f["dad"]["id"]]
    response = set_managers(client, admin_headers, f["child"], ids, approval=False)
    assert response.json()["task_approval_required"] is False
    assert task_state(client, f)["completed"] is True


def test_removing_last_approver_completes_waiting(client, family, admin_headers):
    f = family
    complete(client, f["task"], f["child_headers"])
    response = set_managers(client, admin_headers, f["child"], [f["child"]["id"]])
    assert response.status_code == 200
    assert response.json()["task_approval_required"] is False
    assert task_state(client, f, f["child_headers"])["completed"] is True


def test_deleting_task_removes_waiting(client, family):
    f = family
    complete(client, f["task"], f["child_headers"])
    assert client.delete(f"/api/tasks/{f['task']['id']}", headers=f["mum_headers"]).status_code == 200
    db = SessionLocal()
    try:
        assert db.query(TaskApproval).filter(TaskApproval.task_id == f["task"]["id"]).count() == 0
    finally:
        db.close()


# --- REQ-BE-001 -----------------------------------------------------------------------------------


def test_reporting_and_deciding_change_the_etag(client, family):
    f = family

    def etag():
        return client.get("/api/dashboard/etag", headers=f["mum_headers"]).json()["etag"]

    before = etag()
    complete(client, f["task"], f["child_headers"])
    waiting = etag()
    assert waiting != before
    decide(client, f, f["mum_headers"], False)
    assert etag() != waiting
