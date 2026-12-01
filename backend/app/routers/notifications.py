"""Task approval (REQ-BE-035, REQ-BE-036) and push notification settings and devices (REQ-BE-100..107)."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.services import push, task_approval
from app.services.current_user import get_current_user, require_admin
from app.services.dashboard_service import TaskService

router = APIRouter(prefix="/api")


class ApprovalDecision(BaseModel):
    date: date
    approve: bool


class PushTokenUpdate(BaseModel):
    token: str


class PushConfigUpdate(BaseModel):
    service_account: str
    google_services: str


def _task(db: Session, task_id: int):
    task = TaskService(db).get(task_id)
    if task is None:
        raise HTTPException(404, "Taak niet gevonden")
    return task


# --- approval -------------------------------------------------------------------------------------


@router.get("/task-approvals")
def list_waiting_approvals(user=Depends(get_current_user), db: Session = Depends(get_db)):
    """Occurrences waiting for the caller's approval (REQ-BE-036)."""
    return task_approval.waiting_for(db, user)


@router.get("/tasks/{task_id}/approval")
def get_task_approval(task_id: int, date: date, user=Depends(get_current_user), db: Session = Depends(get_db)):
    return task_approval.get_approval(db, _task(db, task_id), date, user)


@router.post("/tasks/{task_id}/approval")
def decide_task_approval(
    task_id: int, data: ApprovalDecision, user=Depends(get_current_user), db: Session = Depends(get_db)
):
    status = task_approval.decide(db, _task(db, task_id), data.date, user, data.approve)
    return {"ok": True, "status": status}


# --- devices (REQ-BE-101, REQ-BE-105) -------------------------------------------------------------


def _api_token_id(request: Request) -> int:
    token_id = getattr(request.state, "api_token_id", None)
    if token_id is None:
        raise HTTPException(400, "Alleen de mobiele app kan meldingen ontvangen")
    return token_id


@router.get("/app/push-config")
def app_push_config(_user=Depends(get_current_user), db: Session = Depends(get_db)):
    return push.client_config(db)


@router.put("/app/push-token")
def app_register_push_token(
    data: PushTokenUpdate, request: Request, user=Depends(get_current_user), db: Session = Depends(get_db)
):
    token_id = _api_token_id(request)
    try:
        push.register_device(db, token_id, user.id, data.token)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@router.delete("/app/push-token")
def app_unregister_push_token(request: Request, _user=Depends(get_current_user), db: Session = Depends(get_db)):
    push.unregister_device(db, _api_token_id(request))
    return {"ok": True}


# --- settings (REQ-BE-106, REQ-BE-107) ------------------------------------------------------------


@router.get("/admin/push")
def admin_get_push(_admin=Depends(require_admin), db: Session = Depends(get_db)):
    return push.config_to_dict(push.get_config(db))


@router.put("/admin/push")
def admin_save_push(data: PushConfigUpdate, _admin=Depends(require_admin), db: Session = Depends(get_db)):
    try:
        cfg = push.save_config(db, data.service_account, data.google_services)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return push.config_to_dict(cfg)


@router.delete("/admin/push")
def admin_delete_push(_admin=Depends(require_admin), db: Session = Depends(get_db)):
    push.delete_config(db)
    return push.config_to_dict(None)


@router.post("/admin/push/test")
def admin_test_push(admin=Depends(require_admin), db: Session = Depends(get_db)):
    if not push.is_enabled(db):
        raise HTTPException(400, "Meldingen zijn nog niet ingesteld")
    if push.device_count(db, admin.id) == 0:
        raise HTTPException(
            400, "Je hebt geen telefoon die meldingen ontvangt. Log in met de app en sta meldingen toe."
        )
    try:
        sent = push.send_to_persons(db, [admin.id], "Testmelding", "Meldingen van Buddyplan werken", {"type": "test"})
    except push.PushError as exc:
        raise HTTPException(502, str(exc)) from exc
    if sent == 0:
        raise HTTPException(
            400, "Je hebt geen telefoon die meldingen ontvangt. Log in met de app en sta meldingen toe."
        )
    return {"sent": sent}
