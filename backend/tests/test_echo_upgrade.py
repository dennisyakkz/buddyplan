"""REQ-BE-052, REQ-BE-053: the Echo Show program upload and its update API."""

import base64
import hashlib
import io
import json
import zipfile

from app.services import echo_upgrade_service
from app.services.echo_upgrade_service import signed_message

SIGNATURE = base64.b64encode(bytes(range(64))).decode()


def arm_program(size=256, machine=40, elf_class=1):
    head = b"\x7fELF" + bytes([elf_class, 1, 1]) + b"\x00" * 11 + machine.to_bytes(2, "little")
    return head + b"\x00" * (size - len(head))


def release(version, program=None, sha256=None, size=None, signature=SIGNATURE, leave_out=()):
    program = program if program is not None else arm_program()
    manifest = {
        "version": version,
        "size": len(program) if size is None else size,
        "sha256": sha256 or hashlib.sha256(program).hexdigest(),
    }
    files = {"buddyplan-echo": program, "release.json": json.dumps(manifest), "release.sig": signature}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            if name not in leave_out:
                zf.writestr(name, content)
    return buf.getvalue()


def upload(client, headers, content, filename="buddyplan-echo.zip"):
    return client.post(
        "/api/admin/echo-upgrade", headers=headers, files={"file": (filename, content, "application/zip")}
    )


def next_version(client, headers, step=1):
    current = client.get("/api/admin/echo-upgrade", headers=headers).json()["version"] or "0.0.0"
    major, minor, patch = (int(p) for p in current.split("."))
    return f"{major}.{minor}.{patch + step}"


def test_upload_is_reported_and_served(client, admin_headers, make_user):
    _, headers = make_user()
    version = next_version(client, admin_headers)
    program = arm_program(1000)
    response = upload(client, admin_headers, release(version, program))
    assert response.status_code == 200, response.text

    info = client.get("/api/app/echo-upgrade", headers=headers).json()
    assert info["version"] == version
    assert info["size"] == 1000
    assert info["sha256"] == hashlib.sha256(program).hexdigest()
    assert info["uploaded_at"]

    download = client.get("/api/app/echo-upgrade/download", headers=headers)
    assert download.status_code == 200
    assert download.content == program
    signature = client.get("/api/app/echo-upgrade/signature", headers=headers)
    assert signature.status_code == 200
    assert signature.text == SIGNATURE


def test_refused_files_change_nothing(client, admin_headers, monkeypatch):
    upload(client, admin_headers, release(next_version(client, admin_headers)))
    before = client.get("/api/admin/echo-upgrade", headers=admin_headers).json()
    v = next_version(client, admin_headers)
    cases = {
        "not a zip name": (release(v), "buddyplan-echo.bin", "Alleen een releasebestand"),
        "not a zip": (b"PK nope", None, "Ongeldig releasebestand"),
        "no signature": (release(v, leave_out=("release.sig",)), None, "Ongeldig releasebestand"),
        "bad signature": (release(v, signature="kort"), None, "Ongeldig releasebestand"),
        "wrong hash": (release(v, sha256="0" * 64), None, "Ongeldig releasebestand"),
        "wrong size": (release(v, size=5), None, "Ongeldig releasebestand"),
        "bad version": (release("1.2"), None, "Ongeldig releasebestand"),
        "64-bit": (release(v, arm_program(elf_class=2)), None, "geen 32-bit ARM Linux-programma"),
        "x86": (release(v, arm_program(machine=3)), None, "geen 32-bit ARM Linux-programma"),
        "not a program": (release(v, b"#!/bin/sh\n" + b"x" * 30), None, "geen 32-bit ARM Linux-programma"),
        "same version": (release(before["version"]), None, "is niet nieuwer"),
        "older version": (release("0.0.1"), None, "is niet nieuwer"),
    }
    for name, (content, filename, message) in cases.items():
        response = upload(client, admin_headers, content, filename or "buddyplan-echo.zip")
        assert response.status_code == 400, name
        assert message in response.json()["detail"], name

    monkeypatch.setattr(echo_upgrade_service, "MAX_PROGRAM_SIZE", 100)
    response = upload(client, admin_headers, release(v, arm_program(200)))
    assert response.status_code == 400
    assert "groter dan 128 MB" in response.json()["detail"]

    assert client.get("/api/admin/echo-upgrade", headers=admin_headers).json() == before


def test_versions_compare_as_numbers(client, admin_headers):
    current = next_version(client, admin_headers, step=0)
    major, minor, _ = (int(p) for p in current.split("."))
    assert upload(client, admin_headers, release(f"{major}.{minor + 1}.9")).status_code == 200
    # 10 is newer than 9, though "10" < "9" as text
    assert upload(client, admin_headers, release(f"{major}.{minor + 1}.10")).status_code == 200
    assert upload(client, admin_headers, release(f"{major}.{minor + 1}.9")).status_code == 400


def test_only_logged_in_devices_and_admins(client, make_user):
    for path in ("/api/app/echo-upgrade", "/api/app/echo-upgrade/download", "/api/app/echo-upgrade/signature"):
        assert client.get(path).status_code == 401
    _, headers = make_user()
    assert upload(client, headers, release("99.0.0")).status_code == 403


def test_signed_message_is_the_apps():
    # echo_dashboard/internal/update builds the same bytes (TestSignedMessage there).
    assert signed_message("1.2.3", 42, "ab" * 32) == (
        b"buddyplan-echo release\nversion 1.2.3\nsize 42\nsha256 " + b"ab" * 32 + b"\n"
    )


def test_without_an_upload_there_is_none():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.database import Base
    from app.services.echo_upgrade_service import EchoUpgradeService

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        service = EchoUpgradeService(db)
        assert service.get_info() == {"version": None, "size": None, "sha256": None, "uploaded_at": None}
        assert service.get_program_path() is None
