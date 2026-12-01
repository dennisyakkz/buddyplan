"""REQ-BE-100..107: push notifications through Firebase. Firebase itself is replaced by a fake."""

import json
import uuid
from datetime import date

import pytest

from app.database import SessionLocal
from app.models import PushDevice
from app.services import push

TODAY = date.today().isoformat()
PROJECT = "buddyplan-test"

SERVICE_ACCOUNT = {
    "type": "service_account",
    "project_id": PROJECT,
    "private_key_id": "abc",
    "private_key": "-----BEGIN PRIVATE KEY-----\nGEHEIM\n-----END PRIVATE KEY-----\n",
    "client_email": f"firebase-adminsdk@{PROJECT}.iam.gserviceaccount.com",
}
GOOGLE_SERVICES = {
    "project_info": {"project_number": "123456789", "project_id": PROJECT},
    "client": [
        {
            "client_info": {
                "mobilesdk_app_id": "1:123456789:android:abcdef",
                "android_client_info": {"package_name": "nl.buddyplan.mobile"},
            },
            "api_key": [{"current_key": "AIza-public-key"}],
        }
    ],
}


class FakeResponse:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self._body = body or {}
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


class FakeFirebase:
    def __init__(self, monkeypatch):
        self.messages: list[dict] = []
        self.responses: dict[str, FakeResponse] = {}  # by FCM token
        monkeypatch.setattr(push, "_access_token", lambda cfg: "access-token")
        monkeypatch.setattr(push, "_post", self._post)

    def _post(self, url, headers, body):
        assert url == f"https://fcm.googleapis.com/v1/projects/{PROJECT}/messages:send"
        assert headers == {"Authorization": "Bearer access-token"}
        self.messages.append(body["message"])
        return self.responses.get(body["message"]["token"], FakeResponse())

    def to(self, token):
        return [m for m in self.messages if m["token"] == token]


@pytest.fixture
def firebase(monkeypatch):
    return FakeFirebase(monkeypatch)


@pytest.fixture
def configured(client, admin_headers):
    response = save(client, admin_headers)
    assert response.status_code == 200, response.text
    yield
    client.delete("/api/admin/push", headers=admin_headers)


def save(client, headers, service_account=None, google_services=None):
    return client.put(
        "/api/admin/push",
        headers=headers,
        json={
            "service_account": json.dumps(service_account or SERVICE_ACCOUNT),
            "google_services": json.dumps(google_services or GOOGLE_SERVICES),
        },
    )


def register(client, headers, token):
    return client.put("/api/app/push-token", headers=headers, json={"token": token})


def fcm_token() -> str:
    return f"fcm-{uuid.uuid4()}"


# --- REQ-BE-100 / REQ-BE-106 ----------------------------------------------------------------------


def test_disabled_without_settings(client, admin_headers, make_user, firebase):
    client.delete("/api/admin/push", headers=admin_headers)
    person, headers = make_user("Stil")
    register(client, headers, fcm_token())
    db = SessionLocal()
    try:
        assert push.send_to_persons(db, [person["id"]], "Titel", "Tekst") == 0
    finally:
        db.close()
    assert firebase.messages == []
    assert client.get("/api/app/push-config", headers=headers).json() == {"available": False}


def test_settings_used_without_restart(client, admin_headers, make_user, firebase, configured):
    person, headers = make_user("Direct")
    token = fcm_token()
    register(client, headers, token)
    db = SessionLocal()
    try:
        assert push.send_to_persons(db, [person["id"]], "Titel", "Tekst") == 1
    finally:
        db.close()
    assert len(firebase.to(token)) == 1


def test_message_for_http_v1():
    message = push.build_message("tok", "Taak uitgevoerd", "Kind heeft taak", {"task_id": 5}, "approval-5")
    assert message == {
        "message": {
            "token": "tok",
            "notification": {"title": "Taak uitgevoerd", "body": "Kind heeft taak"},
            "data": {"task_id": "5"},
            "android": {"priority": "high", "notification": {"channel_id": "buddyplan", "tag": "approval-5"}},
        }
    }


def test_settings_for_admins_only(client, make_user):
    _person, headers = make_user("Geen admin")
    assert client.get("/api/admin/push", headers=headers).status_code == 403
    assert save(client, headers).status_code == 403
    assert client.post("/api/admin/push/test", headers=headers).status_code == 403


def test_invalid_files_are_refused(client, admin_headers, configured):
    bad_json = client.put(
        "/api/admin/push", headers=admin_headers, json={"service_account": "{nope", "google_services": "{}"}
    )
    assert bad_json.status_code == 400 and "geen geldig JSON-bestand" in bad_json.json()["detail"]

    swapped = save(client, admin_headers, service_account=GOOGLE_SERVICES, google_services=SERVICE_ACCOUNT)
    assert swapped.status_code == 400 and "service-account-sleutel" in swapped.json()["detail"]

    other_project = {**GOOGLE_SERVICES, "project_info": {"project_number": "1", "project_id": "ander-project"}}
    mismatch = save(client, admin_headers, google_services=other_project)
    assert mismatch.status_code == 400 and "verschillende Firebase-projecten" in mismatch.json()["detail"]

    wrong_package = json.loads(json.dumps(GOOGLE_SERVICES))
    wrong_package["client"][0]["client_info"]["android_client_info"]["package_name"] = "com.example"
    package = save(client, admin_headers, google_services=wrong_package)
    assert package.status_code == 400 and "nl.buddyplan.mobile" in package.json()["detail"]

    # The previous settings stay
    assert client.get("/api/admin/push", headers=admin_headers).json()["project_id"] == PROJECT


def test_saved_settings_hide_the_key(client, admin_headers, configured):
    shown = client.get("/api/admin/push", headers=admin_headers)
    assert shown.json()["enabled"] is True
    assert shown.json()["project_id"] == PROJECT
    assert shown.json()["client_email"] == SERVICE_ACCOUNT["client_email"]
    assert "GEHEIM" not in shown.text and "private_key" not in shown.text


def test_remove_switches_off(client, admin_headers, configured, make_user):
    assert client.delete("/api/admin/push", headers=admin_headers).json()["enabled"] is False
    _person, headers = make_user("Uit")
    assert client.get("/api/app/push-config", headers=headers).json() == {"available": False}


# --- REQ-BE-105 -----------------------------------------------------------------------------------


def test_client_config_from_google_services(client, make_user, configured):
    _person, headers = make_user("App")
    response = client.get("/api/app/push-config", headers=headers)
    assert response.json() == {
        "available": True,
        "project_id": PROJECT,
        "app_id": "1:123456789:android:abcdef",
        "api_key": "AIza-public-key",
        "sender_id": "123456789",
    }
    assert "GEHEIM" not in response.text


def test_client_config_unavailable(client, admin_headers, make_user):
    client.delete("/api/admin/push", headers=admin_headers)
    _person, headers = make_user("App2")
    assert client.get("/api/app/push-config", headers=headers).json() == {"available": False}


def test_client_config_needs_login(client):
    assert client.get("/api/app/push-config").status_code == 401


# --- REQ-BE-101 -----------------------------------------------------------------------------------


def devices_of(person_id: int) -> list[str]:
    db = SessionLocal()
    try:
        return [d.fcm_token for d in db.query(PushDevice).filter(PushDevice.person_id == person_id).all()]
    finally:
        db.close()


def test_register_and_update_token(client, make_user):
    person, headers = make_user("Telefoon")
    first, second = fcm_token(), fcm_token()
    assert register(client, headers, first).status_code == 200
    assert register(client, headers, second).status_code == 200
    assert devices_of(person["id"]) == [second]
    assert register(client, headers, " ").status_code == 400


def test_logout_and_revoke_remove_token(client, make_user, admin_headers):
    person, headers = make_user("Weg")
    register(client, headers, fcm_token())
    assert client.delete("/api/app/push-token", headers=headers).status_code == 200
    assert devices_of(person["id"]) == []

    register(client, headers, fcm_token())
    devices = client.get(f"/api/admin/users/{person['id']}/devices", headers=admin_headers).json()
    device_id = devices[0]["device_id"]
    client.delete(f"/api/admin/users/{person['id']}/devices/{device_id}", headers=admin_headers)
    assert devices_of(person["id"]) == []


def test_wall_tablet_does_not_register(client, make_user):
    person, _ = make_user("Tablet")
    login = client.post(
        "/api/auth/login",
        json={
            "username": person["username"],
            "password": "geheim-123",
            "device_id": f"tablet-{uuid.uuid4()}",
            "device_type": "dashboard",
        },
    ).json()
    response = register(client, {"Authorization": f"Bearer {login['token']}"}, fcm_token())
    assert response.status_code == 400


def test_invalid_token_is_removed(client, make_user, firebase, configured):
    person, headers = make_user("Oud")
    stale = fcm_token()
    register(client, headers, stale)
    firebase.responses[stale] = FakeResponse(
        404, {"error": {"status": "NOT_FOUND", "details": [{"errorCode": "UNREGISTERED"}]}}
    )
    db = SessionLocal()
    try:
        assert push.send_to_persons(db, [person["id"]], "Titel", "Tekst") == 0
    finally:
        db.close()
    assert devices_of(person["id"]) == []


def test_sent_to_all_devices(client, make_user, firebase, configured):
    from tests.conftest import login

    person, headers = make_user("Twee")
    second_headers = login(client, person["username"], "geheim-123")
    a, b = fcm_token(), fcm_token()
    register(client, headers, a)
    register(client, second_headers, b)
    db = SessionLocal()
    try:
        assert push.send_to_persons(db, [person["id"]], "Titel", "Tekst") == 2
    finally:
        db.close()


# --- REQ-BE-102, REQ-BE-103 -----------------------------------------------------------------------


@pytest.fixture
def family(client, admin_headers, make_user):
    child, child_headers = make_user("Kind")
    mum, mum_headers = make_user("Mama")
    response = client.put(
        f"/api/admin/users/{child['id']}/task-managers",
        headers=admin_headers,
        json={"tasks_enabled": True, "manager_ids": [child["id"], mum["id"]], "approval_required": True},
    )
    assert response.status_code == 200, response.text
    task = client.post(
        f"/api/tasks?person_id={child['id']}",
        headers=mum_headers,
        json={"title": "Tafel dekken", "anchor_date": TODAY, "repeat_type": "once"},
    ).json()
    child_token, mum_token = fcm_token(), fcm_token()
    register(client, child_headers, child_token)
    register(client, mum_headers, mum_token)
    return task, child, child_headers, child_token, mum, mum_headers, mum_token


def test_approvers_are_notified(client, firebase, configured, family):
    task, child, child_headers, child_token, _mum, _mum_headers, mum_token = family
    client.post(f"/api/tasks/{task['id']}/complete?date={TODAY}", headers=child_headers)
    [message] = firebase.to(mum_token)
    assert message["notification"] == {
        "title": "Taak uitgevoerd",
        "body": f'{child["name"]} heeft taak "Tafel dekken" uitgevoerd',
    }
    assert message["data"] == {"type": "task_approval", "task_id": str(task["id"]), "date": TODAY}
    assert message["android"]["notification"]["tag"] == f"approval-{task['id']}-{TODAY}"
    assert firebase.to(child_token) == []


def test_send_failure_keeps_waiting(client, firebase, configured, family):
    task, child, child_headers, _child_token, _mum, mum_headers, mum_token = family
    firebase.responses[mum_token] = FakeResponse(500, {"error": {"status": "INTERNAL"}})
    response = client.post(f"/api/tasks/{task['id']}/complete?date={TODAY}", headers=child_headers)
    assert response.json()["status"] == "waiting"
    waiting = client.get("/api/task-approvals", headers=mum_headers).json()
    assert any(a["task_id"] == task["id"] for a in waiting)


def test_rejection_notifies_the_person(client, firebase, configured, family):
    task, _child, child_headers, child_token, mum, mum_headers, _mum_token = family
    client.post(f"/api/tasks/{task['id']}/complete?date={TODAY}", headers=child_headers)
    client.post(f"/api/tasks/{task['id']}/approval", headers=mum_headers, json={"date": TODAY, "approve": False})
    [message] = firebase.to(child_token)
    assert message["notification"] == {
        "title": "Taak afgewezen",
        "body": f'{mum["name"]} heeft taak "Tafel dekken" afgewezen',
    }


# --- REQ-BE-107 -----------------------------------------------------------------------------------


def test_test_notification_to_own_devices(client, admin_headers, firebase, configured):
    token = fcm_token()
    register(client, admin_headers, token)
    try:
        response = client.post("/api/admin/push/test", headers=admin_headers)
        assert response.status_code == 200 and response.json()["sent"] >= 1
        message = firebase.to(token)[0]
        assert message["notification"] == {"title": "Testmelding", "body": "Meldingen van Buddyplan werken"}
    finally:
        client.delete("/api/app/push-token", headers=admin_headers)


def test_test_notification_reports_failures(client, admin_headers, firebase, configured):
    client.delete("/api/app/push-token", headers=admin_headers)
    db = SessionLocal()
    try:
        db.query(PushDevice).delete()
        db.commit()
    finally:
        db.close()
    no_device = client.post("/api/admin/push/test", headers=admin_headers)
    assert no_device.status_code == 400 and "geen telefoon" in no_device.json()["detail"]

    token = fcm_token()
    register(client, admin_headers, token)
    firebase.responses[token] = FakeResponse(403, {"error": {"status": "PERMISSION_DENIED"}})
    try:
        refused = client.post("/api/admin/push/test", headers=admin_headers)
        assert refused.status_code == 502 and "Firebase weigerde" in refused.json()["detail"]
    finally:
        client.delete("/api/app/push-token", headers=admin_headers)
