"""Push notifications through Firebase Cloud Messaging (REQ-BE-100..107).

The Firebase project belongs to whoever runs the backend: an administrator uploads the service
account key and the Android app configuration on the 'Meldingen' page. Without them nothing is sent.
"""

import json
import logging
import threading

import requests
from sqlalchemy.orm import Session

from app.models import PersonApiToken, PushConfig, PushDevice

logger = logging.getLogger(__name__)

ANDROID_PACKAGE = "nl.buddyplan.mobile"
FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
SEND_TIMEOUT_SECONDS = 10

_credentials_lock = threading.Lock()
_credentials_cache: dict = {}  # {"key": (project_id, updated_at), "credentials": ...}


class PushError(Exception):
    """Sending failed for a reason the administrator should see (REQ-BE-107)."""


# --- settings (REQ-BE-100, REQ-BE-106) ------------------------------------------------------------


def get_config(db: Session) -> PushConfig | None:
    return db.query(PushConfig).order_by(PushConfig.id).first()


def is_enabled(db: Session) -> bool:
    return get_config(db) is not None


def _load_json(text: str, label: str) -> dict:
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} is geen geldig JSON-bestand") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{label} is geen geldig JSON-bestand")
    return data


def _android_client(google_services: dict) -> dict | None:
    for client in google_services.get("client") or []:
        info = (client.get("client_info") or {}).get("android_client_info") or {}
        if info.get("package_name") == ANDROID_PACKAGE:
            return client
    return None


def validate_files(service_account_text: str, google_services_text: str) -> tuple[dict, dict]:
    """Both files parsed and checked, or a ValueError with a Dutch message (REQ-BE-106)."""
    service_account = _load_json(service_account_text, "De service-account-sleutel")
    if service_account.get("type") != "service_account" or not all(
        service_account.get(k) for k in ("project_id", "private_key", "client_email")
    ):
        raise ValueError(
            "De service-account-sleutel is geen Firebase service-account-sleutel "
            "(Projectinstellingen → Serviceaccounts → Nieuwe privésleutel genereren)"
        )
    google_services = _load_json(google_services_text, "google-services.json")
    project_id = (google_services.get("project_info") or {}).get("project_id")
    if not project_id:
        raise ValueError("google-services.json is geen Android-configuratie van een Firebase-project")
    if project_id != service_account["project_id"]:
        raise ValueError(
            f"De bestanden horen bij verschillende Firebase-projecten ({service_account['project_id']} en {project_id})"
        )
    client = _android_client(google_services)
    if client is None:
        raise ValueError(f"google-services.json bevat geen Android-app met pakketnaam {ANDROID_PACKAGE}")
    if not _client_values(google_services):
        raise ValueError("google-services.json mist de app-id, API-sleutel of sender-id")
    return service_account, google_services


def save_config(db: Session, service_account_text: str, google_services_text: str) -> PushConfig:
    service_account, _google_services = validate_files(service_account_text, google_services_text)
    cfg = get_config(db) or PushConfig()
    cfg.service_account_json = service_account_text
    cfg.google_services_json = google_services_text
    cfg.project_id = service_account["project_id"]
    cfg.client_email = service_account["client_email"]
    db.add(cfg)
    db.commit()
    db.refresh(cfg)
    return cfg


def delete_config(db: Session) -> None:
    db.query(PushConfig).delete()
    db.commit()


def config_to_dict(cfg: PushConfig | None) -> dict:
    """What the 'Meldingen' page shows; never the key itself (REQ-BE-106)."""
    if cfg is None:
        return {"enabled": False, "project_id": None, "client_email": None, "updated_at": None}
    return {
        "enabled": True,
        "project_id": cfg.project_id,
        "client_email": cfg.client_email,
        "updated_at": cfg.updated_at.isoformat() if cfg.updated_at else None,
    }


def _client_values(google_services: dict) -> dict | None:
    client = _android_client(google_services) or {}
    project = google_services.get("project_info") or {}
    keys = client.get("api_key") or []
    values = {
        "project_id": project.get("project_id"),
        "app_id": (client.get("client_info") or {}).get("mobilesdk_app_id"),
        "api_key": keys[0].get("current_key") if keys else None,
        "sender_id": project.get("project_number"),
    }
    return values if all(values.values()) else None


def client_config(db: Session) -> dict:
    """The public values the app starts Firebase with (REQ-BE-105)."""
    cfg = get_config(db)
    values = _client_values(json.loads(cfg.google_services_json)) if cfg else None
    if not values:
        return {"available": False}
    return {"available": True, **values}


# --- devices (REQ-BE-101) -------------------------------------------------------------------------


def register_device(db: Session, api_token_id: int, person_id: int, fcm_token: str) -> None:
    fcm_token = (fcm_token or "").strip()
    if not fcm_token:
        raise ValueError("Firebase-token ontbreekt")
    token = db.get(PersonApiToken, api_token_id)
    if token is None or token.device_type == "dashboard":
        raise ValueError("Alleen de mobiele app kan meldingen ontvangen")
    # A Firebase token belongs to one app installation; drop it from other logins
    db.query(PushDevice).filter(PushDevice.fcm_token == fcm_token, PushDevice.api_token_id != api_token_id).delete()
    device = db.query(PushDevice).filter(PushDevice.api_token_id == api_token_id).first()
    if device is None:
        device = PushDevice(api_token_id=api_token_id, person_id=person_id, fcm_token=fcm_token)
        db.add(device)
    else:
        device.person_id = person_id
        device.fcm_token = fcm_token
    db.commit()


def unregister_device(db: Session, api_token_id: int) -> None:
    db.query(PushDevice).filter(PushDevice.api_token_id == api_token_id).delete()
    db.commit()


def device_count(db: Session, person_id: int) -> int:
    return db.query(PushDevice).filter(PushDevice.person_id == person_id).count()


# --- sending --------------------------------------------------------------------------------------


def _access_token(cfg: PushConfig) -> str:
    from google.auth.transport.requests import Request
    from google.oauth2 import service_account

    key = (cfg.project_id, cfg.updated_at, cfg.client_email)
    with _credentials_lock:
        if _credentials_cache.get("key") != key:
            info = json.loads(cfg.service_account_json)
            _credentials_cache["credentials"] = service_account.Credentials.from_service_account_info(
                info, scopes=[FCM_SCOPE]
            )
            _credentials_cache["key"] = key
        credentials = _credentials_cache["credentials"]
        if not credentials.valid:
            credentials.refresh(Request())
        return credentials.token


def _post(url: str, headers: dict, body: dict) -> requests.Response:  # replaced in tests
    return requests.post(url, headers=headers, json=body, timeout=SEND_TIMEOUT_SECONDS)


def build_message(fcm_token: str, title: str, body: str, data: dict, tag: str | None) -> dict:
    """An HTTP v1 message; the tag lets a later message replace this one on the phone (REQ-BE-104)."""
    notification = {"channel_id": "buddyplan"}
    if tag:
        notification["tag"] = tag
    return {
        "message": {
            "token": fcm_token,
            "notification": {"title": title, "body": body},
            "data": {k: str(v) for k, v in data.items()},
            "android": {"priority": "high", "notification": notification},
        }
    }


def _token_is_gone(response: requests.Response) -> bool:
    if response.status_code == 404:
        return True
    if response.status_code != 400:
        return False
    try:
        details = response.json().get("error", {}).get("details", [])
    except ValueError:
        return False
    return any(d.get("errorCode") == "UNREGISTERED" for d in details)


def send_to_persons(
    db: Session, person_ids, title: str, body: str, data: dict | None = None, tag: str | None = None
) -> int:
    """Sends to all registered devices of these people; returns how many got it.

    Raises PushError when Firebase refuses for another reason than a stale token.
    Without settings nothing is sent (REQ-BE-100).
    """
    cfg = get_config(db)
    person_ids = list(dict.fromkeys(person_ids))
    if cfg is None or not person_ids:
        return 0
    devices = db.query(PushDevice).filter(PushDevice.person_id.in_(person_ids)).all()
    if not devices:
        return 0
    try:
        headers = {"Authorization": f"Bearer {_access_token(cfg)}"}
    except Exception as exc:  # noqa: BLE001 - google-auth raises several kinds
        raise PushError(f"Inloggen bij Firebase mislukt: {exc}") from exc
    url = f"https://fcm.googleapis.com/v1/projects/{cfg.project_id}/messages:send"
    sent, errors = 0, []
    for device in devices:
        try:
            response = _post(url, headers, build_message(device.fcm_token, title, body, data or {}, tag))
        except requests.RequestException as exc:
            errors.append(str(exc))
            continue
        if response.status_code == 200:
            sent += 1
        elif _token_is_gone(response):
            db.delete(device)  # REQ-BE-101: a token Firebase no longer knows
        else:
            errors.append(f"{response.status_code}: {response.text[:200]}")
    db.commit()
    if errors and not sent:
        raise PushError(f"Firebase weigerde de melding ({errors[0]})")
    return sent


def notify(db: Session, person_ids, title: str, body: str, data: dict | None = None, tag: str | None = None) -> None:
    """Like send_to_persons, but a failure is only logged: the action that caused it stands (REQ-BE-102)."""
    try:
        send_to_persons(db, person_ids, title, body, data, tag)
    except Exception:  # noqa: BLE001
        logger.exception("Push notification failed")
        db.rollback()
