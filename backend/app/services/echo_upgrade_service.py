"""The Echo Show program upload and its update API (REQ-BE-052, REQ-BE-053).

The release build (``echo_dashboard/cmd/echo-release``) makes a zip with three files:

- ``buddyplan-echo``: the program;
- ``release.json``: ``{"version": "X.Y.Z", "size": <bytes>, "sha256": "<hex>"}``;
- ``release.sig``: the base64 Ed25519 signature of ``signed_message(version, size, sha256)``.

The backend checks that these agree and that the program is one the device can run, but it does not
check the signature: it has no key. The Echo Show app does (REQ-ECH-030).
"""

import base64
import binascii
import hashlib
import io
import json
import re
import zipfile
from pathlib import Path

from sqlalchemy.orm import Session

from app.database import DATA_DIR
from app.models import EchoUpgrade

PROGRAM = "buddyplan-echo"
MANIFEST = "release.json"
SIGNATURE = "release.sig"
MAX_PROGRAM_SIZE = 128 * 1024 * 1024  # what the device accepts (PROTOCOL.md, "Updating")
EM_ARM = 40

_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def signed_message(version: str, size: int, sha256: str) -> bytes:
    """The bytes the release build signs; the app rebuilds them from the update API's answer."""
    return f"buddyplan-echo release\nversion {version}\nsize {size}\nsha256 {sha256}\n".encode()


def version_key(version: str) -> tuple[int, int, int] | None:
    m = _VERSION.match(version or "")
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


def is_arm32_linux_program(head: bytes) -> bool:
    """An ELF file, 32-bit, little-endian, for ARM: what the Echo Show 8 runs."""
    return (
        len(head) >= 20
        and head[:4] == b"\x7fELF"
        and head[4] == 1  # ELFCLASS32
        and head[5] == 1  # ELFDATA2LSB
        and int.from_bytes(head[18:20], "little") == EM_ARM
    )


class EchoUpgradeService:
    def __init__(self, db: Session):
        self.db = db

    @staticmethod
    def storage_dir() -> Path:
        path = DATA_DIR / "echo-upgrade"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def get_latest(self) -> EchoUpgrade | None:
        return self.db.query(EchoUpgrade).order_by(EchoUpgrade.id.desc()).first()

    def get_info(self) -> dict:
        latest = self.get_latest()
        if not latest:
            return {"version": None, "size": None, "sha256": None, "uploaded_at": None}
        return {
            "version": latest.version,
            "size": latest.size,
            "sha256": latest.sha256,
            "uploaded_at": latest.uploaded_at.isoformat() if latest.uploaded_at else None,
        }

    def upload(self, content: bytes, filename: str) -> EchoUpgrade:
        if not filename.lower().endswith(".zip"):
            raise ValueError("Alleen een releasebestand (.zip) van de Echo Show-app is toegestaan")
        program, version, size, sha256, signature = self._read_release(content)

        latest = self.get_latest()
        if latest and version_key(version) <= version_key(latest.version):
            raise ValueError(f"Versie {version} is niet nieuwer dan de huidige versie {latest.version}")

        storage = self.storage_dir()
        path = storage / f"{PROGRAM}-{version}"
        temp = storage / f"{PROGRAM}-{version}.tmp"
        temp.write_bytes(program)
        temp.replace(path)

        record = EchoUpgrade(version=version, size=size, sha256=sha256, signature=signature, file_path=str(path))
        self.db.add(record)
        self.db.commit()
        self.db.refresh(record)
        for old in storage.iterdir():
            if old != path and old.name.startswith(PROGRAM):
                old.unlink(missing_ok=True)  # only the current version is served
        return record

    @staticmethod
    def _read_release(content: bytes) -> tuple[bytes, str, int, str, str]:
        invalid = ValueError("Ongeldig releasebestand van de Echo Show-app")
        try:
            zf = zipfile.ZipFile(io.BytesIO(content))
            names = set(zf.namelist())
            if not {PROGRAM, MANIFEST, SIGNATURE} <= names:
                raise invalid
            if zf.getinfo(PROGRAM).file_size > MAX_PROGRAM_SIZE:
                raise ValueError("Het programma is groter dan 128 MB")
            manifest = json.loads(zf.read(MANIFEST))
            program = zf.read(PROGRAM)
            signature = zf.read(SIGNATURE).decode("ascii").strip()
        except (zipfile.BadZipFile, json.JSONDecodeError, UnicodeDecodeError, KeyError) as exc:
            raise invalid from exc

        if not isinstance(manifest, dict):
            raise invalid
        version, size, sha256 = manifest.get("version"), manifest.get("size"), manifest.get("sha256")
        if not isinstance(version, str) or version_key(version) is None:
            raise invalid
        if not isinstance(size, int) or size != len(program) or not isinstance(sha256, str):
            raise invalid
        if hashlib.sha256(program).hexdigest() != sha256.lower():
            raise invalid
        try:
            if len(base64.b64decode(signature, validate=True)) != 64:
                raise invalid
        except binascii.Error as exc:
            raise invalid from exc
        if len(program) > MAX_PROGRAM_SIZE:
            raise ValueError("Het programma is groter dan 128 MB")
        if not is_arm32_linux_program(program[:20]):
            raise ValueError("Het programma is geen 32-bit ARM Linux-programma")
        return program, version, size, sha256.lower(), signature

    def get_program_path(self) -> Path | None:
        latest = self.get_latest()
        if not latest:
            return None
        path = Path(latest.file_path)
        return path if path.is_file() else None
