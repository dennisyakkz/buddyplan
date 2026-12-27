"""REQ-BE-025 .. 027: roles of people, and every caregiver for every supported person."""

import importlib.util
from datetime import date
from pathlib import Path

from app.database import SessionLocal

TODAY = date.today().isoformat()


def set_role(client, admin_headers, person, role):
    detail = client.get(f"/api/admin/users/{person['id']}", headers=admin_headers).json()
    body = {
        "username": detail["username"],
        "name": detail["name"],
        "email": detail["email"],
        "is_admin": detail["is_admin"],
        "can_login": detail["can_login"],
        "profile_color": detail["profile_color"],
        "role": role,
    }
    return client.put(f"/api/admin/users/{person['id']}", headers=admin_headers, json=body)


def test_role_default_and_set(client, admin_headers, make_user):
    person, _ = make_user("Rol")
    assert person["role"] == "other"
    for role in ("caregiver", "supported", "other"):
        response = set_role(client, admin_headers, person, role)
        assert response.status_code == 200, response.text
        assert response.json()["role"] == role
    response = set_role(client, admin_headers, person, "baas")
    assert response.status_code == 400
    assert "Kies een rol" in response.json()["detail"]


def test_role_in_api(client, admin_headers, make_user):
    child, child_headers = make_user("Kind")
    set_role(client, admin_headers, child, "supported")
    assert client.get("/api/me", headers=child_headers).json()["role"] == "supported"
    persons = {p["id"]: p for p in client.get("/api/mobile/persons", headers=child_headers).json()}
    assert persons[child["id"]]["role"] == "supported"
    users = {u["id"]: u for u in client.get("/api/app/users", headers=child_headers).json()}
    assert users[child["id"]]["role"] == "supported"


def test_supported_tasks_always_on(client, admin_headers, make_user):
    child, _ = make_user("Kind")
    set_role(client, admin_headers, child, "supported")
    detail = client.get(f"/api/admin/users/{child['id']}", headers=admin_headers).json()
    assert detail["tasks_enabled"] is True
    response = client.put(
        f"/api/admin/users/{child['id']}/task-managers",
        headers=admin_headers,
        json={"tasks_enabled": False, "manager_ids": []},
    )
    assert response.status_code == 200
    assert response.json()["tasks_enabled"] is True


def test_caregiver_manages_every_supported(client, admin_headers, make_user):
    child, child_headers = make_user("Kind")
    mum, mum_headers = make_user("Mama")
    aunt, aunt_headers = make_user("Tante")
    set_role(client, admin_headers, child, "supported")
    set_role(client, admin_headers, mum, "caregiver")

    # the lists name nobody, but the caregiver manages tasks and agenda all the same
    assert client.get(f"/api/tasks/access?person_id={child['id']}", headers=mum_headers).json()["can_manage"]
    assert client.get(f"/api/agenda/access?person_id={child['id']}", headers=mum_headers).json()["can_manage"]
    task = client.post(
        f"/api/tasks?person_id={child['id']}",
        headers=mum_headers,
        json={"title": "Tafel dekken", "anchor_date": TODAY},
    )
    assert task.status_code == 200, task.text

    # someone with the role 'other' does not
    assert not client.get(f"/api/tasks/access?person_id={child['id']}", headers=aunt_headers).json()["can_manage"]
    response = client.post(
        f"/api/tasks?person_id={child['id']}",
        headers=aunt_headers,
        json={"title": "Nee", "anchor_date": TODAY},
    )
    assert response.status_code == 403

    # the caregiver is an approver: approval can be switched on without anyone in the list
    response = client.put(
        f"/api/admin/users/{child['id']}/task-managers",
        headers=admin_headers,
        json={"tasks_enabled": True, "manager_ids": [child["id"]], "approval_required": True},
    )
    assert response.status_code == 200, response.text
    assert response.json()["task_approval_required"] is True
    from app.services import task_approval

    with SessionLocal() as db:
        assert mum["id"] in task_approval.approver_ids(db, child["id"])
        assert aunt["id"] not in task_approval.approver_ids(db, child["id"])


def test_lists_for_others_unchanged(client, admin_headers, make_user):
    """A caregiver does not manage a person with the role 'other' unless the list says so."""
    grandpa, _ = make_user("Opa")
    mum, mum_headers = make_user("Mama")
    set_role(client, admin_headers, mum, "caregiver")
    client.put(
        f"/api/admin/users/{grandpa['id']}/task-managers",
        headers=admin_headers,
        json={"tasks_enabled": True, "manager_ids": [grandpa["id"]]},
    )
    assert not client.get(f"/api/tasks/access?person_id={grandpa['id']}", headers=mum_headers).json()["can_manage"]
    client.put(
        f"/api/admin/users/{grandpa['id']}/task-managers",
        headers=admin_headers,
        json={"tasks_enabled": True, "manager_ids": [grandpa["id"], mum["id"]]},
    )
    assert client.get(f"/api/tasks/access?person_id={grandpa['id']}", headers=mum_headers).json()["can_manage"]


def _migration():
    path = Path(__file__).parent.parent / "alembic" / "versions" / "019_roles_shopping.py"
    spec = importlib.util.spec_from_file_location("migration_019", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_role_migration():
    """The backfill on its own database, so the roles of other tests' people stay as they are."""
    import sqlalchemy as sa

    test_engine = sa.create_engine("sqlite://")
    with test_engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE persons (id INTEGER PRIMARY KEY, tasks_enabled BOOLEAN, role TEXT)"))
        conn.execute(sa.text("CREATE TABLE task_managers (owner_person_id INTEGER, manager_person_id INTEGER)"))
        # 1 parent, 2 child, 3 alone, 4 manages 5 but has tasks itself and is managed by 1 too
        conn.execute(
            sa.text(
                "INSERT INTO persons VALUES (1, 1, 'other'), (2, 1, 'other'), (3, 1, 'other'),"
                " (4, 1, 'other'), (5, 0, 'other')"
            )
        )
        conn.execute(sa.text("INSERT INTO task_managers VALUES (1, 1), (2, 2), (2, 1), (3, 3), (4, 1), (5, 4)"))
        _migration()._backfill_roles(conn)
        roles = dict(conn.execute(sa.text("SELECT id, role FROM persons")).fetchall())
    # 5 has tasks off, so it is not supported; 4 manages someone, so caregiver wins
    assert roles == {1: "caregiver", 2: "supported", 3: "other", 4: "caregiver", 5: "other"}
