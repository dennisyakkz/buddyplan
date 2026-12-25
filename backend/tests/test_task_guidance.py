"""Task guidance (REQ-BE-170 .. 188). The clock is fixed per test and push is replaced by a recorder."""

import io
import uuid
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

import pytest
from PIL import Image

from app.database import SessionLocal
from app.models import (
    AgendaItem,
    Announcement,
    CaregiverAlert,
    Person,
    PersonGuidance,
    Task,
    TaskRun,
)
from app.services import guidance, push, task_steps

DAY = date.today()
DAY_S = DAY.isoformat()


def at(hour, minute=0, second=0, day=DAY):
    return datetime.combine(day, time(hour, minute, second))


@pytest.fixture(autouse=True)
def cleanup(client, admin_headers):
    """Removes the users (and so the tasks) a test made, so later test files see the database as before."""
    with SessionLocal() as db:
        last = max((p.id for p in db.query(Person.id)), default=0)
    yield
    with SessionLocal() as db:
        ids = [p.id for p in db.query(Person.id).filter(Person.id > last)]
    for person_id in ids:
        client.delete(f"/api/admin/users/{person_id}", headers=admin_headers)


@pytest.fixture
def clock(monkeypatch):
    state = SimpleNamespace(now=at(9))
    monkeypatch.setattr(guidance, "_clock", lambda: state.now)
    return state


@pytest.fixture
def sent(monkeypatch):
    calls = []

    def record(db, person_ids, title, body, data=None, tag=None):
        calls.append(SimpleNamespace(ids=sorted(person_ids), title=title, body=body, data=data or {}, tag=tag))

    monkeypatch.setattr(push, "notify", record)
    return calls


@pytest.fixture
def config():
    """The system-wide spread setting, put back after the test."""
    with SessionLocal() as db:
        cfg = guidance.get_config(db)
        before = (cfg.spread, cfg.wait_minutes)
        db.commit()
    yield
    with SessionLocal() as db:
        cfg = guidance.get_config(db)
        cfg.spread, cfg.wait_minutes = before
        db.commit()


def set_managers(client, admin_headers, person, manager_ids, approval=None):
    body = {"tasks_enabled": True, "manager_ids": manager_ids}
    if approval is not None:
        body["approval_required"] = approval
    response = client.put(f"/api/admin/users/{person['id']}/task-managers", headers=admin_headers, json=body)
    assert response.status_code == 200, response.text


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


@pytest.fixture
def home(client, admin_headers, make_user, sent, clock):
    """A resident whose tasks a caregiver manages, without other tasks."""
    resident, resident_headers = make_user("Sam")
    care, care_headers = make_user("Begeleider")
    set_managers(client, admin_headers, resident, [care["id"]])
    return SimpleNamespace(
        client=client,
        admin=admin_headers,
        res=resident,
        res_h=resident_headers,
        care=care,
        care_h=care_headers,
        sent=sent,
        clock=clock,
        pid=resident["id"],
    )


GUIDANCE_DEFAULTS = {
    "moment_kind": "today",
    "duration_estimate": 5,
    "duration_pinned": False,
    "missed": "catch_up",
    "followup_enabled": True,
    "quiet_hours": False,
}


def new_task(h, title, repeat="daily", anchor=DAY_S, steps=None, **fields):
    response = h.client.post(
        f"/api/tasks?person_id={h.pid}",
        headers=h.care_h,
        json={"title": title, "anchor_date": anchor, "repeat_type": repeat},
    )
    assert response.status_code == 200, response.text
    task_id = response.json()["id"]
    if fields:
        r = h.client.put(f"/api/tasks/{task_id}/guidance", headers=h.care_h, json=GUIDANCE_DEFAULTS | fields)
        assert r.status_code == 200, r.text
    if steps is not None:
        r = put_steps(h, task_id, steps)
        assert r.status_code == 200, r.text
    return task_id


def put_steps(h, task_id, steps, headers=None):
    body = [s if isinstance(s, dict) else {"text": s} for s in steps]
    return h.client.put(f"/api/tasks/{task_id}/steps", headers=headers or h.care_h, json={"steps": body})


def state(h, moment=None):
    with SessionLocal() as db:
        s = guidance.person_now(db, h.pid, moment or h.clock.now)
        result = SimpleNamespace(
            now=s.now.task.title if s.now else None,
            next=s.next.task.title if s.next else None,
            choices=[o.task.title for o in s.choices],
        )
        db.commit()
        return result


def act(h, task_id, action, headers=None, day=DAY_S):
    return h.client.post(f"/api/guidance/{task_id}/{action}?date={day}", headers=headers or h.res_h)


def tick(h, moment=None):
    if moment is not None:
        h.clock.now = moment
    with SessionLocal() as db:
        guidance.tick_person(db, h.pid, h.clock.now)


def run_of(task_id, day=DAY):
    with SessionLocal() as db:
        run = db.query(TaskRun).filter(TaskRun.task_id == task_id, TaskRun.run_date == day).first()
        if run is not None:
            db.expunge(run)
        return run


def set_profile(h, **values):
    r = h.client.put(f"/api/admin/users/{h.pid}/guidance", headers=h.admin, json=values)
    assert r.status_code == 200, r.text
    return r.json()


def add_agenda(h, start, end=None, day=DAY, repeat="once", title="Afspraak"):
    with SessionLocal() as db:
        item = AgendaItem(
            person_id=h.pid,
            title=title,
            repeat_type=repeat,
            repeat_weekdays="[]",
            anchor_date=day,
            start_time=start,
            end_time=end,
        )
        db.add(item)
        db.commit()
        return item.id


def announcements(h):
    with SessionLocal() as db:
        return [
            (a.kind, a.priority, a.text)
            for a in db.query(Announcement).filter(Announcement.person_id == h.pid).order_by(Announcement.id)
        ]


def png(width, height):
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (200, 100, 50)).save(buffer, "PNG")
    return buffer.getvalue()


def upload(h, data, name="foto.png", headers=None):
    return h.client.post(
        "/api/step-photos", headers=headers or h.care_h, files={"file": (name, data, "application/octet-stream")}
    )


# --- REQ-BE-170 -----------------------------------------------------------------------------------


def test_task_without_steps_unchanged(home):
    task_id = new_task(home, "Bed opmaken")
    task = home.client.get(f"/api/tasks/{task_id}", headers=home.care_h).json()
    assert task["title"] == "Bed opmaken"
    info = home.client.get(f"/api/tasks/{task_id}/guidance", headers=home.care_h).json()
    assert info["steps"] == [] and info["moment_kind"] == "today" and info["step_mode"] is None
    done = home.client.post(f"/api/tasks/{task_id}/complete?date={DAY_S}", headers=home.res_h)
    assert done.json()["status"] == "done"


def test_steps_crud(home):
    task_id = new_task(home, "Tanden poetsen")
    r = put_steps(home, task_id, ["Borstel pakken", "Poetsen", "Spoelen"])
    assert [s["text"] for s in r.json()["steps"]] == ["Borstel pakken", "Poetsen", "Spoelen"]
    r = put_steps(home, task_id, ["Spoelen", "Borstel pakken"])
    assert [s["text"] for s in r.json()["steps"]] == ["Spoelen", "Borstel pakken"]
    r = put_steps(home, task_id, [])
    assert r.json()["steps"] == []


def test_steps_need_task_manager(home, make_user):
    task_id = new_task(home, "Douchen")
    assert put_steps(home, task_id, ["Aan"], headers=home.res_h).status_code == 403
    _, stranger = make_user("Vreemde")
    assert put_steps(home, task_id, ["Aan"], headers=stranger).status_code == 403
    assert home.client.get(f"/api/tasks/{task_id}/guidance", headers=stranger).status_code == 403


# --- REQ-BE-171 -----------------------------------------------------------------------------------


def test_step_limits(home):
    task_id = new_task(home, "Veel stappen")
    assert put_steps(home, task_id, [f"Stap {i}" for i in range(21)]).status_code == 400
    assert put_steps(home, task_id, [f"Stap {i}" for i in range(20)]).status_code == 200
    assert put_steps(home, task_id, ["x" * 121]).status_code == 400
    assert put_steps(home, task_id, [" "]).status_code == 400
    assert put_steps(home, task_id, [{"text": "Wacht", "timer_seconds": 4}]).status_code == 400
    assert put_steps(home, task_id, [{"text": "Wacht", "timer_seconds": 3601}]).status_code == 400
    assert put_steps(home, task_id, [{"text": "Wacht", "timer_seconds": 3600}]).status_code == 200
    assert put_steps(home, task_id, [{"text": "Pictogram", "icon": "md:bestaat_niet"}]).status_code == 400
    assert put_steps(home, task_id, [{"text": "Pictogram", "icon": "md:shower"}]).status_code == 200


def test_step_photo_scaled(home):
    r = upload(home, png(2000, 1000))
    assert r.status_code == 200, r.text
    name = r.json()["photo"]
    task_id = new_task(home, "Met foto", steps=[{"text": "Kijk", "photo": name}])
    path = task_steps.PHOTO_DIR / name
    with Image.open(path) as image:
        assert max(image.size) == 1024
    assert upload(home, b"geen plaatje").status_code == 400
    assert upload(home, b"x" * (5 * 1024 * 1024 + 1)).status_code == 400
    gif = io.BytesIO()
    Image.new("RGB", (10, 10)).save(gif, "GIF")
    assert upload(home, gif.getvalue()).status_code == 400
    assert task_id


def test_step_photo_access(home, make_user):
    name = upload(home, png(50, 50)).json()["photo"]
    new_task(home, "Foto taak", steps=[{"text": "Kijk", "photo": name}])
    url = f"/api/step-photos/{name}"
    assert home.client.get(url, headers=home.care_h).status_code == 200
    assert home.client.get(url, headers=home.res_h).status_code == 200
    assert home.client.get(url, headers=tablet_headers(home.client, home.care)).status_code == 200
    _, stranger = make_user("Ander")
    assert home.client.get(url, headers=stranger).status_code == 404


def test_step_photo_deleted(home):
    first = upload(home, png(50, 50)).json()["photo"]
    second = upload(home, png(60, 60)).json()["photo"]
    task_id = new_task(home, "Foto's", steps=[{"text": "Een", "photo": first}, {"text": "Twee", "photo": second}])
    assert (task_steps.PHOTO_DIR / first).is_file()
    put_steps(home, task_id, [{"text": "Twee", "photo": second}])
    assert not (task_steps.PHOTO_DIR / first).exists()
    home.client.delete(f"/api/tasks/{task_id}", headers=home.care_h)
    assert not (task_steps.PHOTO_DIR / second).exists()


# --- REQ-BE-172 -----------------------------------------------------------------------------------


def test_step_mode(home):
    task_id = new_task(home, "Uitleg", steps=["Een", "Twee"])
    assert home.client.get(f"/api/tasks/{task_id}/guidance", headers=home.care_h).json()["step_mode"] == "steps"
    r = home.client.put(
        f"/api/tasks/{task_id}/guidance", headers=home.care_h, json=GUIDANCE_DEFAULTS | {"step_mode": "explain"}
    )
    assert r.json()["step_mode"] == "explain"
    bad = GUIDANCE_DEFAULTS | {"step_mode": "anders"}
    assert home.client.put(f"/api/tasks/{task_id}/guidance", headers=home.care_h, json=bad).status_code == 400


def test_step_mode_from_profile(home):
    set_profile(home, profile="zelfstandig")
    task_id = new_task(home, "Zelf", steps=["Een"])
    assert home.client.get(f"/api/tasks/{task_id}/guidance", headers=home.care_h).json()["step_mode"] == "explain"


# --- REQ-BE-173 -----------------------------------------------------------------------------------


def test_builtin_templates(home):
    rows = home.client.get("/api/step-templates", headers=home.care_h).json()
    builtin = {r["name"]: r for r in rows if r["builtin"]}
    assert {"Tanden poetsen", "Douchen", "Aankleden", "Tas inpakken", "Tafel dekken"} <= set(builtin)
    tid = builtin["Tanden poetsen"]["id"]
    assert builtin["Tanden poetsen"]["can_change"] is False
    assert home.client.delete(f"/api/step-templates/{tid}", headers=home.admin).status_code == 403
    task_id = new_task(home, "Poetsen")
    applied = home.client.post(f"/api/tasks/{task_id}/apply-template/{tid}", headers=home.care_h).json()
    assert applied["steps"][0]["text"] == "Pak je tandenborstel"


def test_template_copy_independent(home):
    source = new_task(home, "Bron", steps=["Een", "Twee"])
    name = f"Sjabloon {uuid.uuid4().hex[:6]}"
    tpl = home.client.post("/api/step-templates", headers=home.care_h, json={"task_id": source, "name": name}).json()
    target = new_task(home, "Doel")
    home.client.post(f"/api/tasks/{target}/apply-template/{tpl['id']}", headers=home.care_h)
    put_steps(home, source, ["Anders"])
    put_steps(home, target, ["Een", "Twee", "Drie"])
    rows = {r["id"]: r for r in home.client.get("/api/step-templates", headers=home.care_h).json()}
    assert [s["text"] for s in rows[tpl["id"]]["steps"]] == ["Een", "Twee"]
    info = home.client.get(f"/api/tasks/{target}/guidance", headers=home.care_h).json()
    assert len(info["steps"]) == 3


def test_template_rights(home, client, admin_headers, make_user):
    source = new_task(home, "Bron", steps=["Een"])
    name = f"Van begeleider {uuid.uuid4().hex[:6]}"
    tpl = home.client.post("/api/step-templates", headers=home.care_h, json={"task_id": source, "name": name}).json()
    other, other_h = make_user("Collega")
    set_managers(client, admin_headers, home.res, [home.care["id"], other["id"]])
    own = new_task(home, "Van collega")
    applied = client.post(f"/api/tasks/{own}/apply-template/{tpl['id']}", headers=other_h)
    assert applied.status_code == 200
    assert client.put(f"/api/step-templates/{tpl['id']}", headers=other_h, json={"name": "Mijn"}).status_code == 403
    renamed = client.put(f"/api/step-templates/{tpl['id']}", headers=home.care_h, json={"name": name + " 2"})
    assert renamed.status_code == 200
    assert client.delete(f"/api/step-templates/{tpl['id']}", headers=admin_headers).status_code == 200


# --- REQ-BE-174 -----------------------------------------------------------------------------------


def test_moment_today(home):
    new_task(home, "Vandaag")
    assert state(home, at(0, 5)).now is None  # rest time
    assert state(home, at(9)).now == "Vandaag"


def test_moment_at(home):
    new_task(home, "Om tien", moment_kind="at", moment_time="10:00")
    assert state(home, at(9, 59)).now is None
    assert state(home, at(10)).now == "Om tien"
    bad = GUIDANCE_DEFAULTS | {"moment_kind": "at"}
    task_id = new_task(home, "Zonder tijd")
    assert home.client.put(f"/api/tasks/{task_id}/guidance", headers=home.care_h, json=bad).status_code == 400


def test_moment_window(home):
    new_task(home, "Later venster", moment_kind="between", moment_time="10:00", moment_end="12:00")
    new_task(home, "Vroeg venster", moment_kind="between", moment_time="10:30", moment_end="11:00")
    assert state(home, at(10, 15)).now == "Later venster"
    assert state(home, at(10, 30)).now == "Vroeg venster"  # the one that must be done first
    task_id = new_task(home, "Fout")
    bad = GUIDANCE_DEFAULTS | {"moment_kind": "between", "moment_time": "11:00", "moment_end": "10:00"}
    assert home.client.put(f"/api/tasks/{task_id}/guidance", headers=home.care_h, json=bad).status_code == 400


def test_moment_ready_by(home):
    new_task(home, "Klaar om twaalf", moment_kind="ready_by", moment_time="12:00", duration_estimate=20)
    assert state(home, at(11, 39)).now is None
    assert state(home, at(11, 40)).now == "Klaar om twaalf"


def test_moment_after_task(home):
    first = new_task(home, "Ontbijten", moment_kind="at", moment_time="08:00")
    new_task(home, "Tanden poetsen", moment_kind="after_task", moment_task_id=first)
    assert state(home, at(8, 30)).now == "Ontbijten"
    home.clock.now = at(8, 40)
    assert act(home, first, "done").json()["status"] == "done"
    assert state(home, at(8, 41)).now == "Tanden poetsen"
    lone = new_task(home, "Eigen")
    bad = GUIDANCE_DEFAULTS | {"moment_kind": "after_task", "moment_task_id": lone}
    assert home.client.put(f"/api/tasks/{lone}/guidance", headers=home.care_h, json=bad).status_code == 400


def test_moment_before_agenda_item(home):
    item = add_agenda(home, "15:00", "16:00", repeat="weekly")
    new_task(home, "Tas inpakken", moment_kind="before_item", moment_agenda_item_id=item, moment_minutes=30)
    assert state(home, at(14, 29)).now is None
    assert state(home, at(14, 30)).now == "Tas inpakken"
    tomorrow = DAY + timedelta(days=1)
    with SessionLocal() as db:
        occs = guidance.occurrences(db, home.pid, tomorrow)
        assert [o.due_at for o in occs if o.task.title == "Tas inpakken"] == [None]
        with_item = guidance.occurrences(db, home.pid, DAY + timedelta(days=7))
        assert [o.due_at for o in with_item if o.task.title == "Tas inpakken"] == [
            at(14, 30, day=DAY + timedelta(days=7))
        ]


# --- REQ-BE-175 -----------------------------------------------------------------------------------


def make_routine(h, task_ids, name="Ochtend", **moment):
    body = {"name": name, "task_ids": task_ids, "moment_kind": "at", "moment_time": "08:00"} | moment
    return h.client.post(f"/api/persons/{h.pid}/routines", headers=h.care_h, json=body)


def test_routine_order(home):
    wash = new_task(home, "Wassen")
    dress = new_task(home, "Aankleden")
    r = make_routine(home, [wash, dress])
    assert r.status_code == 200, r.text
    assert state(home, at(7, 59)).now is None
    assert state(home, at(8)).now == "Wassen"
    home.clock.now = at(8, 10)
    act(home, wash, "done")
    assert state(home, at(8, 11)).now == "Aankleden"


def test_routine_skips_absent_tasks(home):
    other_day = (DAY.weekday() + 1) % 7
    a = new_task(home, "Een")
    b = home.client.post(
        f"/api/tasks?person_id={home.pid}",
        headers=home.care_h,
        json={"title": "Niet vandaag", "anchor_date": DAY_S, "repeat_type": "weekdays", "repeat_weekdays": [other_day]},
    ).json()["id"]
    c = new_task(home, "Drie")
    make_routine(home, [a, b, c])
    home.clock.now = at(8, 5)
    act(home, a, "done")
    assert state(home, at(8, 6)).now == "Drie"


def test_task_in_one_routine(home):
    a = new_task(home, "Een")
    assert make_routine(home, [a]).status_code == 200
    again = make_routine(home, [a], name="Avond")
    assert again.status_code == 400
    assert "andere routine" in again.json()["detail"]


# --- REQ-BE-176 -----------------------------------------------------------------------------------


def add_runs(task_id, minutes):
    with SessionLocal() as db:
        for i, m in enumerate(minutes):
            day = DAY - timedelta(days=len(minutes) - i)
            start = at(8, day=day)
            db.add(
                TaskRun(
                    task_id=task_id,
                    run_date=day,
                    started_at=start,
                    done_at=start + timedelta(minutes=m),
                    skipped=False,
                )
            )
        db.commit()


def durations(h, task_id):
    info = h.client.get(f"/api/tasks/{task_id}/guidance", headers=h.care_h).json()
    with SessionLocal() as db:
        effective = guidance.duration(db, db.get(Task, task_id))
    return info["duration_learned"], effective


def test_duration_estimate_first(home):
    task_id = new_task(home, "Nieuw", duration_estimate=12)
    add_runs(task_id, [4, 6])
    assert durations(home, task_id) == (None, 12)


def test_duration_median(home):
    task_id = new_task(home, "Geleerd", duration_estimate=10)
    add_runs(task_id, [4, 8, 6, 7, 30])
    assert durations(home, task_id) == (7, 7)


def test_duration_outliers(home):
    task_id = new_task(home, "Uitschieters", duration_estimate=5)
    add_runs(task_id, [4, 16, 20, 6])  # longer than 15 minutes is left out
    assert durations(home, task_id) == (None, 5)


def test_duration_pinned(home):
    task_id = new_task(home, "Vast", duration_estimate=10, duration_pinned=True)
    add_runs(task_id, [4, 4, 4])
    assert durations(home, task_id) == (4, 10)


# --- REQ-BE-177 -----------------------------------------------------------------------------------


def test_not_in_rest_time(home):
    new_task(home, "Gewoon")
    assert state(home, at(23)).now is None
    new_task(home, "Medicijn", quiet_hours=True)
    assert state(home, at(23)).now == "Medicijn"
    set_profile(home, rest_start="20:00", rest_end="21:00")
    assert state(home, at(23)).now == "Gewoon"


def test_not_during_appointment(home):
    new_task(home, "Opruimen")
    add_agenda(home, "09:00", "10:00")
    add_agenda(home, "11:00")  # without an end time it does not block
    assert state(home, at(9, 30)).now is None
    assert state(home, at(10)).now == "Opruimen"
    assert state(home, at(11, 15)).now == "Opruimen"


def test_not_while_busy(home):
    first = new_task(home, "Eerst", steps=["Een", "Twee"])
    new_task(home, "Daarna")
    assert act(home, first, "start").status_code == 200
    s = state(home)
    assert s.now == "Eerst" and s.next is None


def test_now_order(home):
    new_task(home, "Gewoon")
    new_task(home, "Om half tien", moment_kind="at", moment_time="09:30")
    new_task(home, "Moet om tien klaar", moment_kind="ready_by", moment_time="10:00", duration_estimate=60)
    s = state(home, at(9, 45))
    assert s.now == "Moet om tien klaar"
    assert s.next == "Om half tien"


def test_resident_picks(home):
    set_profile(home, profile="zelfstandig")
    ids = [new_task(home, f"Taak {i}") for i in range(4)]
    s = state(home)
    assert s.now is None and s.choices == ["Taak 0", "Taak 1", "Taak 2"]
    assert act(home, ids[2], "pick").status_code == 200
    s = state(home)
    assert s.now == "Taak 2" and s.choices == [] and s.next == "Taak 0"


def test_next(home):
    new_task(home, "Een")
    new_task(home, "Twee")
    assert state(home).next == "Twee"
    set_profile(home, profile="veel_structuur")
    assert state(home).next is None


def test_now_visibility(home, make_user):
    new_task(home, "Zichtbaar")

    def names(headers):
        body = home.client.get("/api/guidance", headers=headers).json()
        return {p["person_id"]: p for p in body["persons"]}

    assert names(home.care_h)[home.pid]["now"]["title"] == "Zichtbaar"
    assert home.pid in names(home.res_h)
    assert home.pid in names(tablet_headers(home.client, home.care))
    _, stranger = make_user("Buitenstaander")
    assert home.pid not in names(stranger)


# --- REQ-BE-178 -----------------------------------------------------------------------------------


def test_missed_catch_up(home):
    new_task(home, "Inhalen", moment_kind="at", moment_time="10:00")
    add_agenda(home, "09:30", "11:00")
    tick(home, at(10, 30))
    assert state(home).now is None
    tick(home, at(11, 30))
    assert state(home).now == "Inhalen"


def test_missed_skipped(home):
    task_id = new_task(home, "Vervalt", moment_kind="at", moment_time="10:00", missed="lapse", duration_estimate=5)
    add_agenda(home, "09:30", "11:00")
    tick(home, at(10, 6))
    assert run_of(task_id).skipped is True
    assert state(home, at(11, 30)).now is None
    listed = home.client.get(f"/api/tasks?date={DAY_S}&person_id={home.pid}", headers=home.care_h).json()
    assert next(t for t in listed if t["id"] == task_id)["completed"] is False


# --- REQ-BE-179 -----------------------------------------------------------------------------------


def test_start(home):
    task_id = new_task(home, "Met stappen", steps=["Een", "Twee"])
    no_steps = new_task(home, "Zonder")
    assert act(home, no_steps, "start").status_code == 400
    assert act(home, task_id, "start").status_code == 200
    run = run_of(task_id)
    assert run.started_at == at(9) and run.current_step == 0


def test_steps_to_done(home):
    task_id = new_task(home, "Drie stappen", steps=["Een", "Twee", "Drie"])
    act(home, task_id, "start")
    assert act(home, task_id, "step").json()["status"] == "ok"
    assert act(home, task_id, "step").json()["status"] == "ok"
    assert run_of(task_id).current_step == 2
    assert act(home, task_id, "step").json()["status"] == "done"
    assert act(home, task_id, "step").status_code == 409
    explain = new_task(home, "Uitleg", steps=["Een", "Twee"])
    home.client.put(
        f"/api/tasks/{explain}/guidance", headers=home.care_h, json=GUIDANCE_DEFAULTS | {"step_mode": "explain"}
    )
    assert act(home, explain, "done").json()["status"] == "done"


def test_done_with_approval(home, client, admin_headers):
    set_managers(client, admin_headers, home.res, [home.care["id"]], approval=True)
    task_id = new_task(home, "Te bevestigen")
    assert act(home, task_id, "done", headers=tablet_headers(client, home.care)).json()["status"] == "waiting"
    assert state(home).now is None


def test_later_limit(home):
    task_id = new_task(home, "Uitstellen")
    r = act(home, task_id, "later")
    assert r.json()["minutes"] == 10
    assert state(home, at(9, 9)).now is None
    assert state(home, at(9, 10)).now == "Uitstellen"
    home.clock.now = at(9, 10)
    assert act(home, task_id, "later").status_code == 200
    home.clock.now = at(9, 20)
    view = home.client.get("/api/guidance", headers=home.care_h).json()
    me = next(p for p in view["persons"] if p["person_id"] == home.pid)
    assert me["now"]["later_allowed"] is False
    assert act(home, task_id, "later").status_code == 400


def test_timer_step(home):
    task_id = new_task(home, "Timer", steps=[{"text": "Wacht", "timer_seconds": 60}, "Klaar"])
    act(home, task_id, "start")
    tick(home, at(9, 0, 59))
    assert run_of(task_id).current_step == 0
    tick(home, at(9, 1, 1))
    assert run_of(task_id).current_step == 1


def test_pause_and_resume(home):
    task_id = new_task(home, "Pauze", steps=["Een", "Twee", "Drie"])
    new_task(home, "Ander")
    act(home, task_id, "start")
    act(home, task_id, "step")
    tick(home, at(9, 31))
    assert run_of(task_id).paused is True
    assert state(home).now == "Pauze"  # offered again first, nothing else meanwhile
    home.clock.now = at(9, 40)
    act(home, task_id, "start")
    run = run_of(task_id)
    assert run.paused is False and run.current_step == 1


# --- REQ-BE-180 -----------------------------------------------------------------------------------


def kinds(h):
    return [k for k, _p, _t in announcements(h)]


def alerts_for(run_id):
    with SessionLocal() as db:
        return [
            (a.kind, guidance.alert_receivers(a))
            for a in db.query(CaregiverAlert).filter(CaregiverAlert.run_id == run_id)
        ]


def test_chain_steps(home):
    task_id = new_task(home, "Opvolgen")
    tick(home, at(9))
    assert kinds(home) == ["now"]
    tick(home, at(9, 9))
    assert kinds(home) == ["now"]
    tick(home, at(9, 10))
    assert kinds(home) == ["now", "reminder"]
    tick(home, at(9, 20))
    assert kinds(home) == ["now", "reminder", "question"]
    assert run_of(task_id).asking is True
    act(home, task_id, "busy")
    assert run_of(task_id).asking is False
    tick(home, at(9, 30))
    assert alerts_for(run_of(task_id).id) == [("not_done", [home.care["id"]])]
    assert any(c.body.endswith("heeft Opvolgen nog niet gedaan") for c in home.sent)


def test_chain_override(home):
    new_task(home, "Snel", followup_minutes=[1, 2, 3])
    tick(home, at(9))
    tick(home, at(9, 1))
    tick(home, at(9, 2))
    assert kinds(home) == ["now", "reminder", "question"]


def test_chain_off(home):
    new_task(home, "Geen opvolging", followup_enabled=False)
    tick(home, at(9))
    tick(home, at(10))
    assert kinds(home) == ["now"]


def test_chain_restarts_after_later(home):
    task_id = new_task(home, "Later opnieuw")
    tick(home, at(9))
    tick(home, at(9, 10))
    home.clock.now = at(9, 11)
    act(home, task_id, "later")
    tick(home, at(9, 21))  # due again: 'now' again, and the chain from the start
    assert kinds(home) == ["now", "reminder", "now"]
    tick(home, at(9, 30))
    assert kinds(home) == ["now", "reminder", "now"]
    tick(home, at(9, 31))
    assert kinds(home)[-1] == "reminder"


def test_chain_quiet_outside_good_moment(home):
    new_task(home, "Stil")
    add_agenda(home, "09:05", "10:00")
    tick(home, at(9))
    tick(home, at(9, 10))
    tick(home, at(9, 50))
    assert kinds(home) == ["now"]


# --- REQ-BE-181 -----------------------------------------------------------------------------------


def test_reminder_channels(home):
    new_task(home, "Kanalen")
    tick(home, at(9))
    with SessionLocal() as db:
        assert db.get(PersonGuidance, home.pid).signal == 1
    assert announcements(home)[0][:2] == ("now", "normal")
    assert any(
        c.ids == [home.pid] and c.title == "Kanalen" and c.body == "Het is tijd voor kanalen." for c in home.sent
    )
    set_profile(home, channel_dashboard=False, channel_phone=False, channel_echo=False)
    home.sent.clear()
    tick(home, at(9, 10))
    with SessionLocal() as db:
        assert db.get(PersonGuidance, home.pid).signal == 1
    assert kinds(home) == ["now"]
    assert not [c for c in home.sent if c.ids == [home.pid]]


def test_reminder_in_quiet_hours(home):
    new_task(home, "Medicijn", quiet_hours=True)
    tick(home, at(23))
    assert announcements(home)[0][:2] == ("now", "alarm")


def test_undelivered_reminder_moves_chain(home):
    new_task(home, "Niet gehoord")
    tick(home, at(9))
    tick(home, at(9, 10))
    tablet = tablet_headers(home.client, home.care)
    got = home.client.get(f"/api/app/announcements?device_id=echo-1&person_ids={home.pid}", headers=tablet).json()
    reminder = next(a for a in got["announcements"] if a["kind"] == "reminder")
    r = home.client.post(
        f"/api/app/announcements/{reminder['id']}/result",
        headers=tablet,
        json={"device_id": "echo-1", "status": "dropped", "reason": "quiet_hours"},
    )
    assert r.status_code == 200
    tick(home, at(9, 11))
    assert kinds(home) == ["now", "reminder", "question"]


# --- REQ-BE-182 -----------------------------------------------------------------------------------


def test_cant_done_with_help(home):
    task_id = new_task(home, "Moeilijk", steps=["Een"])
    act(home, task_id, "cant")
    act(home, task_id, "help")
    assert state(home).now == "Moeilijk"
    assert act(home, task_id, "done").json()["status"] == "done"
    assert alerts_for(run_of(task_id).id) == []


def test_cant_declined_notifies(home):
    task_id = new_task(home, "Lukt niet")
    new_task(home, "Iets anders")
    act(home, task_id, "cant")
    act(home, task_id, "decline")
    assert alerts_for(run_of(task_id).id) == [("cant", [home.care["id"]])]
    assert any(c.body.endswith("geeft aan dat Lukt niet niet lukt") for c in home.sent)
    assert state(home).now == "Iets anders"


def test_cant_help_times_out(home):
    task_id = new_task(home, "Te lang")
    act(home, task_id, "cant")
    act(home, task_id, "help")
    tick(home, at(9, 14))
    assert alerts_for(run_of(task_id).id) == []
    tick(home, at(9, 15))
    assert alerts_for(run_of(task_id).id) == [("cant", [home.care["id"]])]


def cant_alert(h, task_id):
    act(h, task_id, "cant")
    act(h, task_id, "decline")
    with SessionLocal() as db:
        return db.query(CaregiverAlert).filter(CaregiverAlert.run_id == run_of(task_id).id).one().id


def answer(h, alert_id, value, headers=None, when=None):
    return h.client.post(
        f"/api/guidance/alerts/{alert_id}/answer", headers=headers or h.care_h, json={"answer": value, "time": when}
    )


def test_cant_answers(home):
    later = new_task(home, "Later opnieuw")
    assert answer(home, cant_alert(home, later), "later", when="11:00").status_code == 200
    assert state(home, at(10, 59)).now is None
    assert state(home, at(11)).now == "Later opnieuw"

    skip = new_task(home, "Vervalt vandaag")
    home.clock.now = at(9)
    alert = cant_alert(home, skip)
    open_ = home.client.get("/api/guidance/alerts", headers=home.care_h).json()
    assert any(a["id"] == alert for a in open_)
    answer(home, alert, "skip")
    assert run_of(skip).skipped is True

    coming = new_task(home, "Kom helpen")
    answer(home, cant_alert(home, coming), "coming")
    view = home.client.get("/api/guidance", headers=home.res_h).json()
    me = next(p for p in view["persons"] if p["person_id"] == home.pid)
    assert [c["helper"] for c in me["coming"]] == [home.care["name"]]


def test_cant_first_answer_counts(home, client, admin_headers, make_user):
    other, other_h = make_user("Tweede")
    set_managers(client, admin_headers, home.res, [home.care["id"], other["id"]])
    task_id = new_task(home, "Wie eerst")
    alert = cant_alert(home, task_id)
    home.sent.clear()
    assert answer(home, alert, "coming").status_code == 200
    late = answer(home, alert, "skip", headers=other_h)
    assert late.status_code == 409 and home.care["name"] in late.json()["detail"]
    replaced = [c for c in home.sent if c.tag == f"guidance-alert-{alert}"]
    assert replaced and replaced[0].ids == [other["id"]]
    # The other's answer screen says who picked it up (REQ-MOB-081).
    seen = client.get(f"/api/guidance/alerts/{alert}", headers=other_h).json()
    assert seen["answer"] == "coming" and seen["answered_by"] == home.care["name"]
    assert seen["task"] == "Wie eerst" and seen["person"] == home.res["name"]


def test_alert_detail(home, make_user):
    alert = cant_alert(home, new_task(home, "Open melding"))
    got = home.client.get(f"/api/guidance/alerts/{alert}", headers=home.care_h).json()
    assert got["kind"] == "cant" and got["answer"] is None and got["answered_by"] is None
    assert got["title"] == "Taak lukt niet"
    _stranger, stranger_h = make_user("Vreemde")
    assert home.client.get(f"/api/guidance/alerts/{alert}", headers=stranger_h).status_code == 404


def test_cant_alert_of_deleted_person(home, config):
    spread(home, "round_robin")
    alert = cant_alert(home, new_task(home, "Weg"))
    assert home.client.delete(f"/api/admin/users/{home.pid}", headers=home.admin).status_code == 200
    with SessionLocal() as db:
        guidance.tick(db, at(10))  # does not fail on the task without a person
    assert home.client.get("/api/guidance/alerts", headers=home.care_h).json() == []
    assert answer(home, alert, "skip").status_code == 404


# --- REQ-BE-183 .. 185 ------------------------------------------------------------------------------


def receivers(h, moment=None):
    with SessionLocal() as db:
        return guidance.receivers(db, h.pid, moment or h.clock.now)


def roster(h, blocks):
    r = h.client.put(f"/api/admin/users/{h.pid}/duty-roster", headers=h.admin, json={"blocks": blocks})
    assert r.status_code == 200, r.text


def test_receivers_task_managers(home):
    assert receivers(home) == [home.care["id"]]


def test_receivers_on_duty(home, make_user):
    night, _ = make_user("Nachtdienst")
    roster(home, [{"weekday": DAY.weekday(), "start_time": "08:00", "end_time": "17:00", "caregiver_id": night["id"]}])
    set_profile(home, receivers="duty")
    assert receivers(home, at(9)) == [night["id"]]


def test_receivers_both(home, make_user):
    duty, _ = make_user("Dienst")
    roster(home, [{"weekday": DAY.weekday(), "start_time": "08:00", "end_time": "17:00", "caregiver_id": duty["id"]}])
    set_profile(home, receivers="both")
    assert receivers(home, at(9)) == sorted([home.care["id"], duty["id"]])


def test_receivers_fallback_admins(home):
    set_profile(home, receivers="duty")
    with SessionLocal() as db:
        admins = sorted(p.id for p in db.query(Person).filter(Person.is_admin.is_(True)))
    assert receivers(home, at(9)) == admins


def test_on_duty(home, make_user):
    a, _ = make_user("Vroeg")
    roster(home, [{"weekday": DAY.weekday(), "start_time": "07:00", "end_time": "15:00", "caregiver_id": a["id"]}])
    with SessionLocal() as db:
        assert guidance.on_duty(db, home.pid, at(7)) == [a["id"]]
        assert guidance.on_duty(db, home.pid, at(15)) == []
        assert guidance.on_duty(db, home.pid, at(9) + timedelta(days=1)) == []


def test_on_duty_past_midnight(home, make_user):
    n, _ = make_user("Nacht")
    roster(home, [{"weekday": DAY.weekday(), "start_time": "22:00", "end_time": "07:00", "caregiver_id": n["id"]}])
    with SessionLocal() as db:
        assert guidance.on_duty(db, home.pid, at(23)) == [n["id"]]
        assert guidance.on_duty(db, home.pid, at(6) + timedelta(days=1)) == [n["id"]]
        assert guidance.on_duty(db, home.pid, at(7) + timedelta(days=1)) == []
        assert guidance.on_duty(db, home.pid, at(6)) == []


def spread(h, value, wait=5):
    r = h.client.put("/api/admin/guidance-config", headers=h.admin, json={"spread": value, "wait_minutes": wait})
    assert r.status_code == 200, r.text


@pytest.fixture
def three(home, client, admin_headers, make_user, config):
    others = [make_user(f"Begeleider {i}") for i in range(2)]
    ids = sorted([home.care["id"], *[o[0]["id"] for o in others]])
    set_managers(client, admin_headers, home.res, ids)
    return ids


def alert_sends(h, alert_id):
    return [c.ids for c in h.sent if c.tag == f"guidance-alert-{alert_id}"]


def test_spread_all(home, three):
    spread(home, "all")
    alert = cant_alert(home, new_task(home, "Allen"))
    assert alert_sends(home, alert) == [three]


def test_spread_round_robin(home, three):
    spread(home, "round_robin", wait=5)
    alert = cant_alert(home, new_task(home, "Beurt"))
    assert alert_sends(home, alert) == [[three[0]]]
    with SessionLocal() as db:
        guidance.tick(db, at(9, 4))
    assert alert_sends(home, alert) == [[three[0]]]
    with SessionLocal() as db:
        guidance.tick(db, at(9, 5))
    assert alert_sends(home, alert) == [[three[0]], [three[1]]]


def test_spread_round_robin_rotates(home, three):
    spread(home, "round_robin")
    first = cant_alert(home, new_task(home, "Eerste"))
    second = cant_alert(home, new_task(home, "Tweede"))
    assert alert_sends(home, first) == [[three[0]]]
    assert alert_sends(home, second) == [[three[1]]]


def test_spread_round_robin_all_after_turns(home, three):
    spread(home, "round_robin", wait=5)
    alert = cant_alert(home, new_task(home, "Niemand"))
    for minutes in (5, 10, 15):
        with SessionLocal() as db:
            guidance.tick(db, at(9, minutes))
    assert alert_sends(home, alert) == [[three[0]], [three[1]], [three[2]], three]


# --- REQ-BE-186 -----------------------------------------------------------------------------------


def test_profile_values(home):
    expected = {
        "veel_structuur": ("full", True, "system", False, [5, 10, 15], 1, 5, "steps", "rustig"),
        "gemiddeld": ("card", True, "system", True, [10, 20, 30], 2, 10, "steps", "rustig"),
        "zelfstandig": ("card", False, "resident", True, [15, 30, 60], 3, 15, "explain", "direct"),
        "kind": ("full", True, "system", True, [5, 10, 15], 1, 5, "steps", "speels"),
    }
    for profile, values in expected.items():
        s = set_profile(home, profile=profile)
        got = tuple(
            s[k]
            for k in (
                "now_display",
                "now_auto",
                "chooser",
                "show_next",
                "chain_minutes",
                "later_times",
                "later_minutes",
                "step_mode",
                "tone",
            )
        )
        assert got == values, profile


def test_profile_override(home):
    set_profile(home, profile="kind")
    s = set_profile(home, tone="direct", later_times=3)
    assert s["profile"] == "kind" and s["tone"] == "direct" and s["later_times"] == 3 and s["now_display"] == "full"
    s = set_profile(home, profile="gemiddeld")
    assert s["tone"] == "rustig" and s["later_times"] == 2
    bad = home.client.put(
        f"/api/admin/users/{home.pid}/guidance", headers=home.admin, json={"chain_minutes": [5, 5, 5]}
    )
    assert bad.status_code == 400
    refused = home.client.put(f"/api/admin/users/{home.pid}/guidance", headers=home.care_h, json={"tone": "speels"})
    assert refused.status_code == 403


def test_new_person_profile(home):
    s = home.client.get(f"/api/admin/users/{home.pid}/guidance", headers=home.admin).json()
    assert s["profile"] == "gemiddeld" and s["rest_start"] == "22:00" and s["rest_end"] == "07:00"


# --- REQ-BE-187 -----------------------------------------------------------------------------------


def test_device_view_fields(home):
    task_id = new_task(home, "Tanden poetsen", steps=["Pak je borstel", "Poets"])
    new_task(home, "Bed opmaken")
    tick(home, at(9))
    act(home, task_id, "start")
    body = home.client.get("/api/guidance", headers=tablet_headers(home.client, home.care)).json()
    me = next(p for p in body["persons"] if p["person_id"] == home.pid)
    now = me["now"]
    assert now["title"] == "Tanden poetsen" and now["state"] == "started" and now["current_step"] == 0
    assert [s["text"] for s in now["steps"]] == ["Pak je borstel", "Poets"] and now["step_mode"] == "steps"
    assert now["later_allowed"] is True and now["later_minutes"] == 10 and now["asking"] is False
    assert me["settings"] == {
        "now_display": "card",
        "now_auto": True,
        "chooser": "system",
        "show_next": True,
        "tone": "rustig",
    }
    assert me["signal"] == 1 and me["name"] == home.res["name"]
    assert body["me"] == home.care["id"]
    assert home.client.get("/api/guidance", headers=home.res_h).json()["me"] == home.pid


def test_device_view_revision(home):
    new_task(home, "Revisie")
    first = home.client.get("/api/guidance", headers=home.care_h)
    etag = first.headers["ETag"]
    same = home.client.get("/api/guidance", headers=home.care_h | {"If-None-Match": etag})
    assert same.status_code == 304
    home.clock.now = at(9, 1)
    act(home, _task_id(home, "Revisie"), "later")
    changed = home.client.get("/api/guidance", headers=home.care_h | {"If-None-Match": etag})
    assert changed.status_code == 200 and changed.json()["revision"] != first.json()["revision"]


def _task_id(h, title):
    with SessionLocal() as db:
        return db.query(Task).filter(Task.person_id == h.pid, Task.title == title).one().id


def test_device_actions_rights(home, make_user):
    task_id = new_task(home, "Rechten")
    _, stranger = make_user("Niet van mij")
    assert act(home, task_id, "later", headers=stranger).status_code == 403
    assert act(home, task_id, "later", headers=tablet_headers(home.client, home.care)).status_code == 200
    assert act(home, task_id, "vliegen").status_code == 404


# --- REQ-BE-188 -----------------------------------------------------------------------------------


def test_announcements_for_device(home):
    new_task(home, "Aankondigen")
    tick(home, at(9))
    tablet = tablet_headers(home.client, home.care)
    url = f"/api/app/announcements?device_id=echo-a&person_ids={home.pid}"
    got = home.client.get(url, headers=tablet).json()["announcements"]
    assert len(got) == 1
    a = got[0]
    assert a["kind"] == "now" and a["sound"] == "reminder" and a["priority"] == "normal"
    assert a["text"] == f"{home.res['name']}, het is tijd voor aankondigen."
    assert a["expires_at"].startswith(f"{DAY_S}T09:05:00")
    assert home.client.get(url, headers=tablet).json()["announcements"] == []  # once per device
    other = f"/api/app/announcements?device_id=echo-b&person_ids={home.pid}"
    assert len(home.client.get(other, headers=tablet).json()["announcements"]) == 1
    home.clock.now = at(9, 11)
    late = f"/api/app/announcements?device_id=echo-c&person_ids={home.pid}"
    assert home.client.get(late, headers=tablet).json()["announcements"] == []


def test_announcement_speech_wav(home, monkeypatch, tmp_path):
    from app.routers import guidance as router
    from app.services.voice import settings as voice_settings
    from app.services.voice import speech

    new_task(home, "Spreken")
    tick(home, at(9))
    monkeypatch.setattr(router, "SPEECH_DIR", tmp_path)
    monkeypatch.setattr(router, "speech_available", lambda db: True)
    monkeypatch.setattr(voice_settings, "get_config", lambda db: SimpleNamespace(language="nl-NL", voice="v"))
    monkeypatch.setattr(speech, "make_tts", lambda cfg: object())
    said = []
    monkeypatch.setattr(
        speech, "synthesize", lambda tts, text, lang, voice, pid: said.append(text) or b"\x01\x00" * 2400
    )
    tablet = tablet_headers(home.client, home.care)
    got = home.client.get(f"/api/app/announcements?device_id=echo-s&person_ids={home.pid}", headers=tablet).json()
    url = got["announcements"][0]["speech_url"]
    wav = home.client.get(url, headers=tablet)
    assert wav.status_code == 200 and wav.headers["content-type"] == "audio/wav"
    body = wav.content
    assert body[:4] == b"RIFF" and int.from_bytes(body[24:28], "little") == 24000 and body[22] == 1
    home.client.get(url, headers=tablet)
    assert len(said) == 1  # made once


def test_announcement_without_speech_service(home, monkeypatch):
    from app.routers import guidance as router

    new_task(home, "Geen spraak")
    tick(home, at(9))
    monkeypatch.setattr(router, "speech_available", lambda db: False)
    tablet = tablet_headers(home.client, home.care)
    got = home.client.get(f"/api/app/announcements?device_id=echo-n&person_ids={home.pid}", headers=tablet).json()
    a = got["announcements"][0]
    assert a["speech_url"] is None
    assert home.client.get(f"/api/app/announcements/{a['id']}/speech.wav", headers=tablet).status_code == 503


def test_spoken_texts():
    assert guidance.spoken_text("now", "rustig", "Sam", "Tanden poetsen") == "Sam, het is tijd voor tanden poetsen."
    assert guidance.spoken_text("reminder", "direct", "Sam", "Tanden poetsen") == "Niet vergeten: tanden poetsen."
    assert guidance.spoken_text("question", "speels", "Sam", "Tafel dekken") == "Hoe gaat het met tafel dekken, Sam?"
    assert guidance.spoken_text("now", "rustig", "Sam", "TV uit") == "Sam, het is tijd voor TV uit."


def say(h, action, user_id=None, wall=False, person_id=None):
    from app.models import Person

    with SessionLocal() as db:
        return guidance.voice_step(db, db.get(Person, user_id or h.pid), wall, action, person_id)


def test_voice_step_tools(home, make_user):
    """VER-ECH-071 (REQ-ECH-071): 'volgende', 'klaar' and 'lukt niet' act as the buttons."""
    from app.services.voice import session

    assert session.STEP_TOOL in session.OWN_TOOL_NAMES  # a device can't replace it
    assert say(home, "klaar")["error"] == "Er is nu geen taak om af te ronden"
    task_id = new_task(home, "Douchen", steps=["Kraan open", "Wassen"])
    first = say(home, "volgende")
    assert first["action"] == "start" and first["step"] == {"number": 1, "of": 2, "text": "Kraan open"}
    second = say(home, "klaar")
    assert second["action"] == "step" and second["step"]["text"] == "Wassen"
    assert say(home, "klaar")["status"] == "done"
    assert run_of(task_id).current_step == 1

    other = new_task(home, "Opruimen")
    assert say(home, "lukt_niet")["action"] == "cant"
    assert run_of(other).cant == "offered"
    assert say(home, "zingen")["error"].startswith("Onbekende actie")

    # On a wall dashboard with two persons busy, the assistant asks whose it is.
    noor, _ = make_user("Noor")
    set_managers(home.client, home.admin, noor, [home.care["id"]])
    r = home.client.post(
        f"/api/tasks?person_id={noor['id']}",
        headers=home.care_h,
        json={"title": "Ontbijten", "anchor_date": DAY_S, "repeat_type": "daily"},
    )
    assert r.status_code == 200, r.text
    both = say(home, "klaar", user_id=home.care["id"], wall=True)
    assert {home.pid, noor["id"]} <= {p["person_id"] for p in both["persons"]}
    done = say(home, "klaar", user_id=home.care["id"], wall=True, person_id=noor["id"])
    assert done["task"] == "Ontbijten" and done["status"] == "done"
    # The resident's own phone can't act for someone else.
    assert say(home, "klaar", person_id=noor["id"])["error"] == "Deze persoon kan ik hier niet zien"


def test_step_speech(home, monkeypatch, tmp_path):
    """VER-BE-118 (REQ-BE-188): a step's text spoken, made once per text."""
    from app.routers import guidance as router
    from app.services.voice import settings as voice_settings
    from app.services.voice import speech

    task_id = new_task(home, "Douchen", steps=["Kraan open"])
    step_id = home.client.get(f"/api/tasks/{task_id}/guidance", headers=home.care_h).json()["steps"][0]["id"]
    monkeypatch.setattr(router, "SPEECH_DIR", tmp_path)
    monkeypatch.setattr(router, "speech_available", lambda db: True)
    monkeypatch.setattr(voice_settings, "get_config", lambda db: SimpleNamespace(language="nl-NL", voice="v"))
    monkeypatch.setattr(speech, "make_tts", lambda cfg: object())
    said = []
    monkeypatch.setattr(
        speech, "synthesize", lambda tts, text, lang, voice, pid: said.append(text) or b"\x01\x00" * 2400
    )
    tablet = tablet_headers(home.client, home.care)
    wav = home.client.get(f"/api/app/steps/{step_id}/speech.wav", headers=tablet)
    assert wav.status_code == 200 and wav.content[:4] == b"RIFF"
    home.client.get(f"/api/app/steps/{step_id}/speech.wav", headers=tablet)
    assert said == ["Kraan open"]
    put_steps(home, task_id, ["Kraan dicht"])
    new_id = home.client.get(f"/api/tasks/{task_id}/guidance", headers=home.care_h).json()["steps"][0]["id"]
    home.client.get(f"/api/app/steps/{new_id}/speech.wav", headers=tablet)
    assert said == ["Kraan open", "Kraan dicht"]
    with SessionLocal() as db:
        router.purge_speech(db)
    assert len(list((tmp_path / "steps").glob("*.wav"))) == 1
    assert home.client.get("/api/app/steps/999999/speech.wav", headers=tablet).status_code == 404
