"""Shopping lists, stores and products, shopping tasks and the photo store (REQ-BE-190 .. 199)."""

from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import ShoppingProduct, Task
from app.services import shopping
from app.services.current_user import get_current_user, require_admin

router = APIRouter(prefix="/api")


class ItemIn(BaseModel):
    id: int | None = None
    product_id: int | None = None  # informative: the name decides the product (REQ-BE-198)
    name: str
    quantity: int = 1
    note: str = ""
    photo_id: int | None = None


class StoreIn(BaseModel):
    name: str | None = None
    search_url: str | None = None


class ProductIn(BaseModel):
    name: str | None = None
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
    # only a photo the client sent counts (an older app may leave it out)
    return None if items is None else [i.model_dump(exclude_unset=True) for i in items]


def _store_or_404(db: Session, store_id: str):
    store = shopping.get_store(db, store_id)
    if store is None:
        raise HTTPException(404, "Winkel niet gevonden")
    return store


def _product_or_404(db: Session, product_id: int):
    product = db.get(ShoppingProduct, product_id)
    if product is None:
        raise HTTPException(404, "Product niet gevonden")
    return product


@router.get("/shopping/stores")
def stores(_user=Depends(get_current_user), db: Session = Depends(get_db)):
    return [shopping.store_to_dict(db, s) for s in shopping.all_stores(db)]


@router.post("/shopping/stores")
def create_store(data: StoreIn, user=Depends(get_current_user), db: Session = Depends(get_db)):
    return shopping.store_to_dict(db, shopping.create_store(db, user, data.name or "", data.search_url))


@router.put("/shopping/stores/{store_id}")
def update_store(store_id: str, data: StoreIn, user=Depends(get_current_user), db: Session = Depends(get_db)):
    store = shopping.update_store(
        db, user, _store_or_404(db, store_id), data.name, data.search_url, data.model_fields_set
    )
    return shopping.store_to_dict(db, store)


@router.delete("/shopping/stores/{store_id}")
def delete_store(store_id: str, user=Depends(get_current_user), db: Session = Depends(get_db)):
    shopping.delete_store(db, user, _store_or_404(db, store_id))
    return {"ok": True}


@router.post("/shopping/stores/{store_id}/logo")
async def set_logo(
    store_id: str, file: UploadFile = File(...), user=Depends(get_current_user), db: Session = Depends(get_db)
):
    shopping.require_admin(user)
    data = await file.read(shopping.MAX_PHOTO_BYTES + 1)
    return shopping.store_to_dict(db, shopping.set_store_logo(db, user, _store_or_404(db, store_id), data))


@router.delete("/shopping/stores/{store_id}/logo")
def remove_logo(store_id: str, user=Depends(get_current_user), db: Session = Depends(get_db)):
    return shopping.store_to_dict(db, shopping.set_store_logo(db, user, _store_or_404(db, store_id), None))


@router.get("/shopping/stores/{store_id}/products")
def products(store_id: str, q: str = "", user=Depends(get_current_user), db: Session = Depends(get_db)):
    shopping.require_editor(user)
    store = _store_or_404(db, store_id)
    return [shopping.product_to_dict(db, p) for p in shopping.products(db, store.id, q)]


@router.post("/shopping/stores/{store_id}/products")
def create_product(store_id: str, data: ProductIn, user=Depends(get_current_user), db: Session = Depends(get_db)):
    store = _store_or_404(db, store_id)
    return shopping.product_to_dict(db, shopping.create_product(db, user, store.id, data.name or "", data.photo_id))


@router.put("/shopping/products/{product_id}")
def update_product(product_id: int, data: ProductIn, user=Depends(get_current_user), db: Session = Depends(get_db)):
    product = shopping.update_product(
        db, user, _product_or_404(db, product_id), data.name, data.photo_id, data.model_fields_set
    )
    return shopping.product_to_dict(db, product)


@router.delete("/shopping/products/{product_id}")
def delete_product(product_id: int, user=Depends(get_current_user), db: Session = Depends(get_db)):
    shopping.delete_product(db, user, _product_or_404(db, product_id))
    return {"ok": True}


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
def suggestions(
    store: str,
    q: str = "",
    list_id: int | None = None,
    _user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return shopping.suggestions(db, store, q, list_id)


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
