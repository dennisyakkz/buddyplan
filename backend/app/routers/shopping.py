"""Shopping lists, shopping tasks and the photo store (REQ-BE-190 .. 196)."""

from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Task
from app.services import shopping
from app.services.current_user import get_current_user, require_admin

router = APIRouter(prefix="/api")


class ItemIn(BaseModel):
    id: int | None = None
    name: str
    quantity: int = 1
    note: str = ""
    photo_id: int | None = None


class ListCreate(BaseModel):
    name: str
    store: str
    favourite: bool = False
    items: list[ItemIn] = []


class ListUpdate(BaseModel):
    name: str | None = None
    favourite: bool | None = None
    items: list[ItemIn] | None = None


class MarkIn(BaseModel):
    state: str | None = None  # picked | missing | None (undo)


class CleanupIn(BaseModel):
    days: int = 180


def _list_or_404(db: Session, list_id: int):
    lst = shopping.get_list(db, list_id)
    if lst is None:
        raise HTTPException(404, shopping.NOT_FOUND)
    return lst


def _items(items: list[ItemIn] | None) -> list[dict] | None:
    return None if items is None else [i.model_dump() for i in items]


@router.get("/shopping/stores")
def stores(_user=Depends(get_current_user)):
    return shopping.STORES


@router.get("/shopping/lists")
def lists(store: str | None = Query(None), _user=Depends(get_current_user), db: Session = Depends(get_db)):
    return [shopping.list_to_dict(db, lst) for lst in shopping.all_lists(db, store)]


@router.post("/shopping/lists")
def create_list(data: ListCreate, user=Depends(get_current_user), db: Session = Depends(get_db)):
    lst = shopping.create_list(db, user, data.name, data.store, data.favourite, _items(data.items))
    return shopping.list_to_dict(db, lst)


@router.get("/shopping/lists/{list_id}")
def get_list(list_id: int, _user=Depends(get_current_user), db: Session = Depends(get_db)):
    return shopping.list_to_dict(db, _list_or_404(db, list_id))


@router.put("/shopping/lists/{list_id}")
def update_list(list_id: int, data: ListUpdate, user=Depends(get_current_user), db: Session = Depends(get_db)):
    lst = shopping.update_list(db, user, _list_or_404(db, list_id), data.name, data.favourite, _items(data.items))
    return shopping.list_to_dict(db, lst)


@router.post("/shopping/lists/{list_id}/copy")
def copy_list(list_id: int, user=Depends(get_current_user), db: Session = Depends(get_db)):
    return shopping.list_to_dict(db, shopping.copy_list(db, user, _list_or_404(db, list_id)))


@router.delete("/shopping/lists/{list_id}")
def delete_list(list_id: int, user=Depends(get_current_user), db: Session = Depends(get_db)):
    shopping.delete_list(db, user, _list_or_404(db, list_id))
    return {"ok": True}


@router.get("/shopping/suggestions")
def suggestions(store: str, q: str = "", _user=Depends(get_current_user), db: Session = Depends(get_db)):
    return shopping.suggestions(db, store, q)


@router.post("/shopping/photos")
async def upload_photo(
    store: str = Form(...),
    source_url: str | None = Form(None),
    file: UploadFile = File(...),
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    shopping.require_editor(user)
    data = await file.read(shopping.MAX_PHOTO_BYTES + 1)
    return shopping.photo_to_dict(shopping.save_photo(db, store, data, source_url))


@router.get("/shopping/photos/{name}")
def get_photo(name: str, _user=Depends(get_current_user)):
    """Only for logged-in people (REQ-BE-194)."""
    return FileResponse(shopping.photo_path(name), headers={"Cache-Control": "private, max-age=2592000"})


def _shopping_task(db: Session, task_id: int) -> Task:
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(404, "Taak niet gevonden")
    return task


@router.get("/shopping/tasks/{task_id}")
def task_view(
    task_id: int,
    date_str: str | None = Query(None, alias="date"),
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    day = date.fromisoformat(date_str) if date_str else date.today()
    return shopping.task_view(db, _shopping_task(db, task_id), day, user)


@router.put("/shopping/tasks/{task_id}/items/{item_id}")
def set_mark(
    task_id: int,
    item_id: int,
    data: MarkIn,
    date_str: str | None = Query(None, alias="date"),
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    day = date.fromisoformat(date_str) if date_str else date.today()
    task = _shopping_task(db, task_id)
    shopping.set_mark(db, task, item_id, day, data.state, user)
    return shopping.task_view(db, task, day, user)


@router.get("/admin/shopping-photos")
def photo_stats(days: int = 180, _admin=Depends(require_admin), db: Session = Depends(get_db)):
    return shopping.photo_stats(db, days)


@router.post("/admin/shopping-photos/cleanup")
def cleanup(data: CleanupIn, _admin=Depends(require_admin), db: Session = Depends(get_db)):
    return shopping.cleanup(db, data.days)
