"""REQ-BE-160 .. 163: linked devices, the SSH switch per Echo Show and the shared SSH keys."""

import base64
import logging
import os
import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import ADMIN_PASSWORD, ADMIN_USERNAME


def _string(data: bytes) -> bytes:
    return len(data).to_bytes(4, "big") + data


def _mpint(value: int) -> bytes:
    raw = value.to_bytes((value.bit_length() + 8) // 8, "big")
    return _string(raw)


def make_key(key_type="ssh-ed25519", bits=3072, comment="iemand@laptop"):
    t = key_type.encode()
    if key_type in ("ssh-ed25519", "sk-ssh-ed25519@openssh.com"):
        blob = _string(t) + _string(os.urandom(32))
    elif key_type == "ssh-rsa":
        blob = (
            _string(t) + _mpint(65537) + _mpint((1 << (bits - 1)) | int.from_bytes(os.urandom(bits // 8), "big") >> 1)
        )
    elif "nistp" in key_type:
        curve = key_type.split("-")[-1].split("@")[0]
        blob = _string(t) + _string(curve.encode()) + _string(b"\x04" + os.urandom(64))
    elif key_type == "ssh-dss":
        blob = _string(t) + _mpint(7) + _mpint(11) + _mpint(13) + _mpint(17)
    else:
        raise ValueError(key_type)
    if key_type.startswith("sk-"):
        blob += _string(b"ssh:")
    return f"{key_type} {base64.b64encode(blob).decode()} {comment}"


@pytest.fixture
def browser() -> TestClient:
    return TestClient(app, follow_redirects=False)


@pytest.fixture(autouse=True)
def clean(client, admin_headers):
    """Start every test with no keys and every Echo switched off."""
    from app.database import SessionLocal
    from app.models import EchoDevice, SshKey

    db = SessionLocal()
    db.query(SshKey).delete()
    db.query(EchoDevice).delete()
    db.commit()
    db.close()


def echo_login(client, username=ADMIN_USERNAME, password=ADMIN_PASSWORD, name="Echo Show 8 (keuken)"):
    device_id = f"echo-{uuid.uuid4()}"
    response = client.post(
        "/api/auth/login",
        json={
            "username": username,
            "password": password,
            "device_id": device_id,
            "device_name": name,
            "device_type": "dashboard",
        },
    )
    assert response.status_code == 200, response.text
    return device_id, {"Authorization": f"Bearer {response.json()['token']}"}


def access(client, headers, can_apply=True):
    response = client.get(f"/api/app/device-access?can_apply={'true' if can_apply else 'false'}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def add_key(client, admin_headers, name="Laptop", key=None):
    return client.post(
        "/api/admin/ssh-keys",
        headers=admin_headers,
        json={"name": name, "public_key": make_key() if key is None else key},
    )


def switch(client, admin_headers, device_id, enabled):
    return client.put(f"/api/admin/devices/{device_id}/ssh", headers=admin_headers, json={"enabled": enabled})


def devices(client, admin_headers):
    response = client.get("/api/admin/devices", headers=admin_headers)
    assert response.status_code == 200, response.text
    return response.json()


# VER-BE-096 (REQ-BE-160)
def test_page_admin_only(browser, client, make_user):
    person, headers = make_user()
    browser.post("/login", data={"username": person["username"], "password": "geheim-123"})
    response = browser.get("/admin/apparaten")
    assert response.status_code == 303 and response.headers["location"] == "/dashboard"
    assert client.get("/api/admin/devices", headers=headers).status_code == 403
    assert add_key(client, headers).status_code == 403
    assert client.delete("/api/admin/ssh-keys/1", headers=headers).status_code == 403
    assert switch(client, headers, "x", True).status_code == 403

    admin = TestClient(app, follow_redirects=False)
    admin.post("/login", data={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD})
    html = admin.get("/admin/apparaten").text
    assert "Gekoppelde apparaten" in html
    assert 'href="/admin/apparaten" class="active"' in html


def test_lists_devices(client, admin_headers, make_user):
    person, user_headers = make_user()
    echo_id, echo_headers = echo_login(client, person["username"], "geheim-123")
    tablet_id, _ = echo_login(client, name="Wandtablet")
    access(client, echo_headers, can_apply=False)

    listed = {d["device_id"]: d for d in devices(client, admin_headers)["devices"]}
    assert listed[echo_id]["device_type"] == "echo"
    assert listed[echo_id]["echo"] == {"ssh_enabled": False, "can_apply": False}
    assert listed[echo_id]["user_name"] == person["name"]
    assert listed[echo_id]["device_name"] == "Echo Show 8 (keuken)"
    assert listed[tablet_id]["device_type"] == "dashboard"
    assert listed[tablet_id]["echo"] is None
    assert switch(client, admin_headers, tablet_id, True).status_code == 404

    access(client, echo_headers, can_apply=True)
    listed = {d["device_id"]: d for d in devices(client, admin_headers)["devices"]}
    assert listed[echo_id]["echo"]["can_apply"] is True


def test_switch_per_device(client, admin_headers):
    add_key(client, admin_headers)
    one, one_headers = echo_login(client)
    two, two_headers = echo_login(client)
    access(client, one_headers)
    access(client, two_headers)

    assert switch(client, admin_headers, one, True).json() == {"ssh_enabled": True, "can_apply": True}
    assert access(client, one_headers)["ssh"]["enabled"] is True
    assert access(client, two_headers)["ssh"] == {"enabled": False, "authorized_keys": []}

    switch(client, admin_headers, one, False)
    assert access(client, one_headers)["ssh"]["enabled"] is False


def test_add_and_remove_key(client, admin_headers):
    key = make_key(comment="wordt vervangen")
    response = add_key(client, admin_headers, "Laptop thuis", key)
    assert response.status_code == 200, response.text
    added = response.json()
    assert added["name"] == "Laptop thuis"
    assert added["key_type"] == "ssh-ed25519"
    assert added["fingerprint"].startswith("SHA256:") and "=" not in added["fingerprint"]
    assert [k["name"] for k in devices(client, admin_headers)["keys"]] == ["Laptop thuis"]

    assert client.delete(f"/api/admin/ssh-keys/{added['id']}", headers=admin_headers).status_code == 200
    assert devices(client, admin_headers)["keys"] == []
    assert client.delete(f"/api/admin/ssh-keys/{added['id']}", headers=admin_headers).status_code == 404


def test_upload_pub_file(client, admin_headers):
    """The page uploads a .pub file by sending its text, the same as a pasted key."""
    admin = TestClient(app, follow_redirects=False)
    admin.post("/login", data={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD})
    html = admin.get("/admin/apparaten").text
    assert 'type="file" id="key-file" accept=".pub' in html
    pub_file = make_key("ecdsa-sha2-nistp256") + "\n"
    assert add_key(client, admin_headers, "Werkplek", pub_file).status_code == 200


def test_revoked_device_switched_off(client, admin_headers, make_user):
    person, user_headers = make_user()
    echo_id, echo_headers = echo_login(client, person["username"], "geheim-123")
    access(client, echo_headers)
    switch(client, admin_headers, echo_id, True)

    response = client.delete(f"/api/admin/users/{person['id']}/devices/{echo_id}", headers=admin_headers)
    assert response.status_code == 200
    assert echo_id not in {d["device_id"] for d in devices(client, admin_headers)["devices"]}
    assert switch(client, admin_headers, echo_id, True).status_code == 404

    # Logged in again, the device starts with SSH off
    echo_login_again = client.post(
        "/api/auth/login",
        json={
            "username": person["username"],
            "password": "geheim-123",
            "device_id": echo_id,
            "device_type": "dashboard",
        },
    )
    headers = {"Authorization": f"Bearer {echo_login_again.json()['token']}"}
    assert access(client, headers)["ssh"]["enabled"] is False


def test_deleted_user_device_switched_off(client, admin_headers, make_user):
    person, _ = make_user()
    echo_id, echo_headers = echo_login(client, person["username"], "geheim-123")
    access(client, echo_headers)
    switch(client, admin_headers, echo_id, True)
    assert client.delete(f"/api/admin/users/{person['id']}", headers=admin_headers).status_code == 200

    from app.database import SessionLocal
    from app.models import EchoDevice

    db = SessionLocal()
    assert db.get(EchoDevice, echo_id).ssh_enabled is False
    db.close()


# VER-BE-097 (REQ-BE-161)
@pytest.mark.parametrize(
    "key_type",
    [
        "ssh-ed25519",
        "ecdsa-sha2-nistp256",
        "ecdsa-sha2-nistp384",
        "ecdsa-sha2-nistp521",
        "sk-ssh-ed25519@openssh.com",
        "sk-ecdsa-sha2-nistp256@openssh.com",
        "ssh-rsa",
    ],
)
def test_accepted_key_types(client, admin_headers, key_type):
    key = make_key(key_type, comment="eigen commentaar")
    response = add_key(client, admin_headers, f"Sleutel {key_type}", key)
    assert response.status_code == 200, response.text
    echo_id, echo_headers = echo_login(client)
    access(client, echo_headers)
    switch(client, admin_headers, echo_id, True)
    lines = access(client, echo_headers)["ssh"]["authorized_keys"]
    type_, data = key.split()[:2]
    assert lines == [f"{type_} {data} Sleutel {key_type}"]


def _corrupt(key):
    type_, data, *_ = key.split()
    return f"{type_} {data[:-8]}AAAAAAA="


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----", "privésleutel"),
        (make_key() + "\n" + make_key(), "één sleutel"),
        ('command="/bin/sh" ' + make_key(), "Opties"),
        ('from="10.0.0.0/8" ' + make_key(), "Opties"),
        ("ssh-ed25519 niet-base64!!", "beschadigd"),
        (_corrupt(make_key()), "beschadigd"),
        ("ssh-rsa " + make_key().split()[1], "past niet"),
        (make_key("ssh-rsa", bits=2048), "3072"),
        (make_key("ssh-dss"), "ssh-dss"),
        ("hallo wereld", "geen publieke SSH-sleutel"),
        ("", "Vul"),
    ],
)
def test_refused_keys(client, admin_headers, text, message):
    response = add_key(client, admin_headers, "Fout", text)
    assert response.status_code == 400
    assert message in response.json()["detail"]
    assert devices(client, admin_headers)["keys"] == []


def test_key_limits(client, admin_headers):
    key = make_key()
    assert add_key(client, admin_headers, "Een", key).status_code == 200
    duplicate = add_key(client, admin_headers, "Twee", key.rsplit(" ", 1)[0] + " ander-commentaar")
    assert "al in de lijst" in duplicate.json()["detail"]
    assert "naam" in add_key(client, admin_headers, "Een").json()["detail"]
    assert "naam" in add_key(client, admin_headers, "").json()["detail"]
    assert "50" in add_key(client, admin_headers, "x" * 51).json()["detail"]
    assert "50" in add_key(client, admin_headers, "regel\nnog een").json()["detail"]
    for i in range(9):
        assert add_key(client, admin_headers, f"Sleutel {i}").status_code == 200
    eleventh = add_key(client, admin_headers, "Elf")
    assert eleventh.status_code == 400 and "10" in eleventh.json()["detail"]
    assert len(devices(client, admin_headers)["keys"]) == 10


# VER-BE-098 (REQ-BE-162)
def test_api_reports_access(client, admin_headers):
    add_key(client, admin_headers, "A")
    add_key(client, admin_headers, "B")
    echo_id, echo_headers = echo_login(client)
    access(client, echo_headers)
    switch(client, admin_headers, echo_id, True)
    body = access(client, echo_headers)
    assert body["ssh"]["enabled"] is True
    assert [line.rsplit(" ", 1)[1] for line in body["ssh"]["authorized_keys"]] == ["A", "B"]
    assert isinstance(body["revision"], str) and body["revision"]


def test_api_revision_changes(client, admin_headers):
    one, one_headers = echo_login(client)
    _, two_headers = echo_login(client)
    first = access(client, one_headers)["revision"]
    assert access(client, one_headers)["revision"] == first

    switch(client, admin_headers, one, True)
    on = access(client, one_headers)["revision"]
    assert on != first

    key_id = add_key(client, admin_headers).json()["id"]
    with_key = access(client, one_headers)["revision"]
    assert with_key != on

    other = access(client, two_headers)["revision"]
    two_id = [d["device_id"] for d in devices(client, admin_headers)["devices"] if d["echo"] and d["device_id"] != one]
    for device_id in two_id:
        switch(client, admin_headers, device_id, True)
        switch(client, admin_headers, device_id, False)
    assert access(client, one_headers)["revision"] == with_key
    assert access(client, two_headers)["revision"] == other

    client.delete(f"/api/admin/ssh-keys/{key_id}", headers=admin_headers)
    assert access(client, one_headers)["revision"] == on


def test_api_records_device(client, admin_headers):
    from app.database import SessionLocal
    from app.models import EchoDevice

    echo_id, echo_headers = echo_login(client)
    assert echo_id not in {d["device_id"] for d in devices(client, admin_headers)["devices"] if d["echo"]}
    access(client, echo_headers, can_apply=False)
    db = SessionLocal()
    echo = db.get(EchoDevice, echo_id)
    assert echo.can_apply is False and echo.last_seen_at is not None
    db.close()


def test_api_off_has_no_keys(client, admin_headers):
    add_key(client, admin_headers)
    _, echo_headers = echo_login(client)
    assert access(client, echo_headers)["ssh"] == {"enabled": False, "authorized_keys": []}


def test_api_needs_login(client, browser):
    assert client.get("/api/app/device-access").status_code == 401
    browser.post("/login", data={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD})
    assert browser.get("/api/app/device-access").status_code == 400


# VER-BE-099 (REQ-BE-163)
def test_changes_logged(client, admin_headers, caplog):
    caplog.set_level(logging.INFO, logger="app.services.device_access")
    key = make_key()
    key_id = add_key(client, admin_headers, "Laptop", key).json()["id"]
    echo_id, echo_headers = echo_login(client, name="Echo Show 5 (slaapkamer)")
    access(client, echo_headers)
    switch(client, admin_headers, echo_id, True)
    switch(client, admin_headers, echo_id, True)  # no change, no line
    switch(client, admin_headers, echo_id, False)
    client.delete(f"/api/admin/ssh-keys/{key_id}", headers=admin_headers)

    lines = [r.getMessage() for r in caplog.records if r.name == "app.services.device_access"]
    assert len(lines) == 4, lines
    assert "admin added SSH key 'Laptop' (SHA256:" in lines[0]
    assert lines[1] == "Device access: admin switched SSH on on 'Echo Show 5 (slaapkamer)'"
    assert lines[2] == "Device access: admin switched SSH off on 'Echo Show 5 (slaapkamer)'"
    assert "admin removed SSH key 'Laptop' (SHA256:" in lines[3]
    assert key.split()[1] not in "\n".join(lines)
