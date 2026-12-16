"""Linked devices and SSH access to the Echo Shows (REQ-BE-160 .. 163)."""

import base64
import binascii
import hashlib
import json
import logging
import re
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.models import EchoDevice, Person, PersonApiToken, SshKey

logger = logging.getLogger(__name__)

MAX_KEYS = 10
MAX_NAME = 50
MIN_RSA_BITS = 3072

# Key type, and for ECDSA the curve the key blob must name (REQ-BE-161)
KEY_TYPES = {
    "ssh-ed25519": None,
    "ecdsa-sha2-nistp256": "nistp256",
    "ecdsa-sha2-nistp384": "nistp384",
    "ecdsa-sha2-nistp521": "nistp521",
    "sk-ssh-ed25519@openssh.com": None,
    "sk-ecdsa-sha2-nistp256@openssh.com": "nistp256",
    "ssh-rsa": None,
}
_TYPE_LIKE = re.compile(r"^(ssh-|ecdsa-|sk-)")


class KeyRefused(ValueError):
    """A key or name that is refused, with a Dutch message for the admin."""


def _read_string(blob: bytes, pos: int) -> tuple[bytes, int]:
    if pos + 4 > len(blob):
        raise KeyRefused("De sleutel is beschadigd.")
    length = int.from_bytes(blob[pos : pos + 4], "big")
    end = pos + 4 + length
    if end > len(blob):
        raise KeyRefused("De sleutel is beschadigd.")
    return blob[pos + 4 : end], end


def parse_public_key(text: str) -> tuple[str, str, str]:
    """Return (type, base64, fingerprint) of one plain OpenSSH public key, or raise KeyRefused."""
    if "PRIVATE KEY" in text:
        raise KeyRefused("Dit is een privésleutel. Gebruik de publieke sleutel (het .pub-bestand).")
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    if not lines:
        raise KeyRefused("Vul een publieke sleutel in.")
    if len(lines) > 1:
        raise KeyRefused("Voeg één sleutel tegelijk toe.")
    parts = lines[0].split()
    key_type = parts[0]
    if key_type not in KEY_TYPES:
        if any(part in KEY_TYPES for part in parts[1:]):
            raise KeyRefused("Opties voor de sleutel (zoals command= of from=) zijn niet toegestaan.")
        if _TYPE_LIKE.match(key_type):
            raise KeyRefused(f"Sleuteltype {key_type} wordt niet geaccepteerd.")
        raise KeyRefused("Dit is geen publieke SSH-sleutel.")
    if len(parts) < 2:
        raise KeyRefused("De sleutel is onvolledig.")
    encoded = parts[1]
    try:
        blob = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise KeyRefused("De sleutel is beschadigd.") from None
    inner_type, pos = _read_string(blob, 0)
    if inner_type.decode("ascii", "replace") != key_type:
        raise KeyRefused("Het sleuteltype past niet bij de sleutel.")
    if key_type == "ssh-rsa":
        _, pos = _read_string(blob, pos)  # public exponent
        modulus, pos = _read_string(blob, pos)
        if int.from_bytes(modulus, "big").bit_length() < MIN_RSA_BITS:
            raise KeyRefused(f"Een RSA-sleutel moet minstens {MIN_RSA_BITS} bits hebben.")
    elif KEY_TYPES[key_type]:
        curve, pos = _read_string(blob, pos)
        if curve.decode("ascii", "replace") != KEY_TYPES[key_type]:
            raise KeyRefused("Het sleuteltype past niet bij de sleutel.")
        _, pos = _read_string(blob, pos)
    else:
        point, pos = _read_string(blob, pos)
        if len(point) != 32:
            raise KeyRefused("De sleutel is beschadigd.")
    if key_type.startswith("sk-"):
        _, pos = _read_string(blob, pos)  # application
    if pos != len(blob):
        raise KeyRefused("De sleutel is beschadigd.")
    digest = base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")
    return key_type, encoded, f"SHA256:{digest}"


def _admin_label(admin: Person) -> str:
    return getattr(admin, "username", None) or getattr(admin, "name", "") or f"id {admin.id}"


def key_line(key: SshKey) -> str:
    return f"{key.key_type} {key.key_data} {key.name}"


def key_to_dict(key: SshKey) -> dict:
    return {
        "id": key.id,
        "name": key.name,
        "key_type": key.key_type,
        "fingerprint": key.fingerprint,
        "created_at": key.created_at.isoformat() if key.created_at else None,
    }


def list_keys(db: Session) -> list[SshKey]:
    return db.query(SshKey).order_by(SshKey.name).all()


def add_key(db: Session, admin: Person, name: str, text: str) -> SshKey:
    name = (name or "").strip()
    if not name:
        raise KeyRefused("Geef de sleutel een naam.")
    if len(name) > MAX_NAME or not name.isprintable():
        raise KeyRefused(f"De naam mag hoogstens {MAX_NAME} tekens hebben, op één regel.")
    key_type, encoded, fingerprint = parse_public_key(text or "")
    if db.query(SshKey).filter(SshKey.name == name).first():
        raise KeyRefused("Er is al een sleutel met deze naam.")
    if db.query(SshKey).filter(SshKey.fingerprint == fingerprint).first():
        raise KeyRefused("Deze sleutel staat al in de lijst.")
    if db.query(SshKey).count() >= MAX_KEYS:
        raise KeyRefused(f"Er kunnen hoogstens {MAX_KEYS} sleutels zijn.")
    # The key's own comment is dropped: the name becomes the comment of its authorized_keys line
    key = SshKey(name=name, key_type=key_type, key_data=encoded, fingerprint=fingerprint)
    db.add(key)
    db.commit()
    logger.info("Device access: %s added SSH key %r (%s)", _admin_label(admin), name, fingerprint)  # REQ-BE-163
    return key


def remove_key(db: Session, admin: Person, key_id: int) -> bool:
    key = db.get(SshKey, key_id)
    if not key:
        return False
    name, fingerprint = key.name, key.fingerprint
    db.delete(key)
    db.commit()
    logger.info("Device access: %s removed SSH key %r (%s)", _admin_label(admin), name, fingerprint)  # REQ-BE-163
    return True


def _active_tokens(db: Session, device_id: str | None = None) -> list[PersonApiToken]:
    query = db.query(PersonApiToken).filter(PersonApiToken.revoked_at.is_(None))
    if device_id is not None:
        query = query.filter(PersonApiToken.device_id == device_id)
    return query.order_by(PersonApiToken.last_used_at.desc().nullslast(), PersonApiToken.created_at.desc()).all()


def _switch_off_orphans(db: Session) -> None:
    """A device whose logins were all revoked or deleted with their user gets SSH off (REQ-BE-160)."""
    active = {token.device_id for token in _active_tokens(db)}
    changed = False
    for echo in db.query(EchoDevice).filter(EchoDevice.ssh_enabled.is_(True)).all():
        if echo.device_id not in active:
            echo.ssh_enabled = False
            changed = True
            logger.info("Device access: SSH switched off on device %r, which has no login any more", echo.device_id)
    if changed:
        db.commit()


def list_devices(db: Session) -> list[dict]:
    """Every logged-in device, with the SSH switch for the Echo Shows (REQ-BE-160)."""
    _switch_off_orphans(db)
    echos = {echo.device_id: echo for echo in db.query(EchoDevice).all()}
    devices = []
    for token in _active_tokens(db):
        echo = echos.get(token.device_id)
        devices.append(
            {
                "device_id": token.device_id,
                "device_name": token.device_name or "Onbekend apparaat",
                "device_type": "echo" if echo else (token.device_type or "mobile"),
                "user_name": token.person.name if token.person else "",
                "last_used_at": token.last_used_at.isoformat() if token.last_used_at else None,
                "echo": None if echo is None else {"ssh_enabled": echo.ssh_enabled, "can_apply": echo.can_apply},
            }
        )
    return devices


def set_ssh(db: Session, admin: Person, device_id: str, enabled: bool) -> EchoDevice | None:
    echo = db.get(EchoDevice, device_id)
    tokens = _active_tokens(db, device_id)
    if echo is None or not tokens:
        return None
    if echo.ssh_enabled != enabled:
        echo.ssh_enabled = enabled
        db.commit()
        logger.info(  # REQ-BE-163
            "Device access: %s switched SSH %s on %r",
            _admin_label(admin),
            "on" if enabled else "off",
            tokens[0].device_name,
        )
    return echo


def device_revoked(db: Session) -> None:
    """Called after a login is revoked or a user deleted."""
    _switch_off_orphans(db)


def access_for(db: Session, device_id: str, can_apply: bool) -> dict:
    """The access setting of one device; marks it as an Echo Show (REQ-BE-162)."""
    echo = db.get(EchoDevice, device_id)
    if echo is None:
        echo = EchoDevice(device_id=device_id)
        db.add(echo)
    echo.can_apply = can_apply
    echo.last_seen_at = datetime.now(UTC)
    db.commit()
    keys = [key_line(key) for key in list_keys(db)] if echo.ssh_enabled else []
    revision = hashlib.sha256(json.dumps([echo.ssh_enabled, keys]).encode()).hexdigest()[:16]
    return {"ssh": {"enabled": echo.ssh_enabled, "authorized_keys": keys}, "revision": revision}
