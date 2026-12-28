"""Shopping lists, stores and products, shopping tasks, the photo store and its clean-up (REQ-BE-190 .. 199)."""

import hashlib
import io
import secrets
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import DATA_DIR
from app.models import (
    Person,
    ShoppingItem,
    ShoppingList,
    ShoppingMark,
    ShoppingPhoto,
    ShoppingProduct,
    ShoppingStore,
    Task,
)
from app.services import roles

PHOTO_DIR = DATA_DIR / "shopping-photos"
MAX_PHOTO_BYTES = 5 * 1024 * 1024
PHOTO_SIDE = 1024
LOGO_SIDE = 256
MAX_ITEMS = 30
MAX_SUGGESTIONS = 10
STATES = ("picked", "missing")

NO_RIGHTS = "Geen rechten om boodschappenlijsten te beheren"
ATTACHED = "Deze lijst hoort nog bij een taak"
STORE_IN_USE = "Deze winkel heeft nog boodschappenlijsten"
PRODUCT_IN_USE = "Dit product staat nog op een boodschappenlijst"
NO_STORE_RIGHTS = "Alleen een beheerder kan winkels aanpassen"
NOT_FOUND = "Boodschappenlijst niet gevonden"


def _now() -> datetime:
    """Naive UTC, as SQLite gives datetimes back."""
    return datetime.now(UTC).replace(tzinfo=None)


def may_edit_lists(user) -> bool:
    """REQ-BE-190: everyone except a supported person."""
    return roles.role_of(user) != roles.SUPPORTED


def require_editor(user) -> None:
    if not may_edit_lists(user):
        raise HTTPException(403, NO_RIGHTS)


def get_list(db: Session, list_id: int) -> ShoppingList | None:
    return db.get(ShoppingList, list_id)


# --- stores (REQ-BE-193) --------------------------------------------------------------------------


def require_admin(user) -> None:
    if not getattr(user, "is_admin", False):
        raise HTTPException(403, NO_STORE_RIGHTS)


def all_stores(db: Session) -> list[ShoppingStore]:
    return db.query(ShoppingStore).order_by(ShoppingStore.position, func.lower(ShoppingStore.name)).all()


def get_store(db: Session, store_id: str) -> ShoppingStore | None:
    return db.get(ShoppingStore, store_id) if store_id else None


def store_name(db: Session, store_id: str) -> str:
    store = get_store(db, store_id)
    return store.name if store else store_id


def store_to_dict(db: Session, store: ShoppingStore) -> dict:
    products = db.query(func.count(ShoppingProduct.id)).filter(ShoppingProduct.store == store.id).scalar()
    lists = db.query(func.count(ShoppingList.id)).filter(ShoppingList.store == store.id).scalar()
    return {
        "id": store.id,
        "name": store.name,
        "search_url": store.search_url,
        "logo_id": store.logo_photo_id,
        "logo_url": photo_url(store.logo),
        "product_count": products,
        "list_count": lists,
    }


def _check_store(db: Session, store_id: str) -> str:
    if get_store(db, store_id) is None:
        raise HTTPException(400, "Kies een winkel")
    return store_id


def _check_store_fields(db: Session, name: str, search_url: str | None, exclude_id: str | None = None):
    name = (name or "").strip()
    if not 1 <= len(name) <= 40:
        raise HTTPException(400, "Een winkel heeft een naam van 1 tot 40 tekens")
    q = db.query(ShoppingStore).filter(func.lower(ShoppingStore.name) == name.lower())
    if exclude_id is not None:
        q = q.filter(ShoppingStore.id != exclude_id)
    if q.first():
        raise HTTPException(400, f"Er is al een winkel '{name}'")
    url = (search_url or "").strip() or None
    if url is not None and (not url.startswith("https://") or "{q}" not in url or len(url) > 500):
        raise HTTPException(400, "Het zoekadres begint met https:// en bevat {q} op de plek van de zoektekst")
    return name, url


def create_store(db: Session, user, name: str, search_url: str | None) -> ShoppingStore:
    require_admin(user)
    name, url = _check_store_fields(db, name, search_url)
    key = "s" + secrets.token_hex(4)
    while get_store(db, key):
        key = "s" + secrets.token_hex(4)
    last = db.query(func.max(ShoppingStore.position)).scalar() or 0
    store = ShoppingStore(id=key, name=name, search_url=url, position=last + 1, created_at=_now())
    db.add(store)
    db.commit()
    db.refresh(store)
    return store


def update_store(db: Session, user, store: ShoppingStore, name: str | None, search_url: str | None, fields: set):
    require_admin(user)
    new_name, url = _check_store_fields(
        db,
        store.name if name is None else name,
        search_url if "search_url" in fields else store.search_url,
        exclude_id=store.id,
    )
    store.name, store.search_url = new_name, url
    db.commit()
    db.refresh(store)
    return store


def set_store_logo(db: Session, user, store: ShoppingStore, data: bytes | None) -> ShoppingStore:
    """A new logo (or None to remove it); the old one is left to the clean-up (REQ-BE-196)."""
    require_admin(user)
    old = store.logo_photo_id
    store.logo_photo_id = save_photo(db, store.id, data, side=LOGO_SIDE).id if data is not None else None
    db.flush()
    refresh_photo_use(db, {i for i in (old, store.logo_photo_id) if i})
    db.commit()
    db.refresh(store)
    return store


def delete_store(db: Session, user, store: ShoppingStore) -> None:
    """Refused while lists use it; its products go with it."""
    require_admin(user)
    if db.query(ShoppingList.id).filter(ShoppingList.store == store.id).first():
        raise HTTPException(400, STORE_IN_USE)
    products = db.query(ShoppingProduct).filter(ShoppingProduct.store == store.id).all()
    photos = {p.photo_id for p in products if p.photo_id} | ({store.logo_photo_id} if store.logo_photo_id else set())
    for product in products:
        db.delete(product)
    db.delete(store)
    db.flush()
    refresh_photo_use(db, photos)
    db.commit()


# --- products (REQ-BE-198) ------------------------------------------------------------------------


def _check_product_name(name: str) -> str:
    name = (name or "").strip()
    if not 1 <= len(name) <= 80:
        raise HTTPException(400, "Een artikel heeft een naam van 1 tot 80 tekens")
    return name


def product_by_name(db: Session, store: str, name: str) -> ShoppingProduct | None:
    return (
        db.query(ShoppingProduct)
        .filter(ShoppingProduct.store == store, ShoppingProduct.name_key == name.strip().lower())
        .first()
    )


def _check_photo(db: Session, store: str, photo_id) -> int | None:
    if photo_id is None:
        return None
    photo = db.get(ShoppingPhoto, int(photo_id))
    if photo is None or photo.store != store:
        raise HTTPException(400, "Foto niet gevonden")
    return photo.id


def list_count(db: Session, product_id: int) -> int:
    return (
        db.query(func.count(func.distinct(ShoppingItem.list_id))).filter(ShoppingItem.product_id == product_id).scalar()
    )


def product_to_dict(db: Session, product: ShoppingProduct) -> dict:
    return {
        "id": product.id,
        "store": product.store,
        "name": product.name,
        "photo_id": product.photo_id,
        "photo_url": photo_url(product.photo),
        "list_count": list_count(db, product.id),
    }


def products(db: Session, store: str, text: str = "") -> list[ShoppingProduct]:
    q = db.query(ShoppingProduct).filter(ShoppingProduct.store == store)
    text = (text or "").strip().lower()
    if text:
        q = q.filter(ShoppingProduct.name_key.contains(text, autoescape=True))
    return q.order_by(ShoppingProduct.name_key).all()


def _rename(db: Session, product: ShoppingProduct, name: str) -> None:
    other = product_by_name(db, product.store, name)
    if other is not None and other.id != product.id:
        raise HTTPException(400, f"Er is al een product '{other.name}' bij {store_name(db, product.store)}")
    product.name, product.name_key = name, name.lower()
    # the items keep a copy of the name (REQ-BE-198: lists show the product's new name)
    db.query(ShoppingItem).filter(ShoppingItem.product_id == product.id).update({"name": name})


def _set_product_photo(db: Session, product: ShoppingProduct, photo_id: int | None) -> None:
    if product.photo_id == photo_id:
        return
    old = product.photo_id
    product.photo_id = photo_id
    product.updated_at = _now()
    db.flush()
    refresh_photo_use(db, {i for i in (old, photo_id) if i})


def create_product(db: Session, user, store: str, name: str, photo_id=None) -> ShoppingProduct:
    require_editor(user)
    store = _check_store(db, store)
    name = _check_product_name(name)
    if product_by_name(db, store, name):
        raise HTTPException(400, f"Er is al een product '{name}' bij {store_name(db, store)}")
    product = ShoppingProduct(store=store, name=name, name_key=name.lower(), updated_at=_now())
    db.add(product)
    db.flush()
    _set_product_photo(db, product, _check_photo(db, store, photo_id))
    db.commit()
    db.refresh(product)
    return product


def update_product(db: Session, user, product: ShoppingProduct, name: str | None, photo_id, fields: set):
    require_editor(user)
    if name is not None:
        _rename(db, product, _check_product_name(name))
    if "photo_id" in fields:
        _set_product_photo(db, product, _check_photo(db, product.store, photo_id))
    product.updated_at = _now()
    db.commit()
    db.refresh(product)
    return product


def delete_product(db: Session, user, product: ShoppingProduct) -> None:
    require_editor(user)
    if db.query(ShoppingItem.id).filter(ShoppingItem.product_id == product.id).first():
        raise HTTPException(400, PRODUCT_IN_USE)
    photo = product.photo_id
    db.delete(product)
    db.flush()
    if photo:
        refresh_photo_use(db, {photo})
    db.commit()


def _product_for_item(db: Session, store: str, name: str) -> tuple[ShoppingProduct, bool]:
    """The store's product with this name (ignoring case), made when there is none yet."""
    product = product_by_name(db, store, name)
    if product is not None:
        return product, False
    product = ShoppingProduct(store=store, name=name, name_key=name.lower(), updated_at=_now())
    db.add(product)
    db.flush()
    return product, True


# --- lists (REQ-BE-190) ---------------------------------------------------------------------------


def photo_url(photo: ShoppingPhoto | None) -> str | None:
    return f"/api/shopping/photos/{photo.file}" if photo else None


def item_to_dict(item: ShoppingItem) -> dict:
    product = item.product
    return {
        "id": item.id,
        "product_id": item.product_id,
        "name": product.name if product else item.name,
        "quantity": item.quantity,
        "note": item.note or "",
        "photo_id": product.photo_id if product else None,
        "photo_url": photo_url(product.photo) if product else None,
    }


def attached_tasks(db: Session, list_id: int) -> list[Task]:
    return db.query(Task).filter(Task.shopping_list_id == list_id).order_by(Task.anchor_date, Task.id).all()


def list_to_dict(db: Session, lst: ShoppingList, with_items: bool = True) -> dict:
    names = {p.id: p.name for p in db.query(Person.id, Person.name)}
    out = {
        "id": lst.id,
        "name": lst.name,
        "store": lst.store,
        "store_name": store_name(db, lst.store),
        "favourite": bool(lst.favourite),
        "item_count": len(lst.items),
        "tasks": [
            {
                "id": t.id,
                "title": t.title,
                "person_id": t.person_id,
                "person_name": names.get(t.person_id),
                "anchor_date": t.anchor_date.isoformat() if t.anchor_date else None,
                "repeat_type": t.repeat_type,
            }
            for t in attached_tasks(db, lst.id)
        ],
    }
    if with_items:
        out["items"] = [item_to_dict(i) for i in lst.items]
    return out


def all_lists(db: Session, store: str | None = None) -> list[ShoppingList]:
    """Favourites first, then by store and name (REQ-BE-190)."""
    q = db.query(ShoppingList)
    if store:
        q = q.filter(ShoppingList.store == store)
    order = {s.id: i for i, s in enumerate(all_stores(db))}
    return sorted(q.all(), key=lambda lst: (not lst.favourite, order.get(lst.store, 99), lst.name.lower()))


def _check_name(db: Session, name: str, store: str, exclude_id: int | None = None) -> str:
    name = (name or "").strip()
    if not 1 <= len(name) <= 60:
        raise HTTPException(400, "Een lijst heeft een naam van 1 tot 60 tekens")
    q = db.query(ShoppingList).filter(ShoppingList.store == store, func.lower(ShoppingList.name) == name.lower())
    if exclude_id is not None:
        q = q.filter(ShoppingList.id != exclude_id)
    if q.first():
        raise HTTPException(400, f"Er is al een lijst '{name}' voor {store_name(db, store)}")
    return name


def _check_items(db: Session, store: str, items: list[dict]) -> list[dict]:
    if len(items) > MAX_ITEMS:
        raise HTTPException(400, f"Een lijst heeft hoogstens {MAX_ITEMS} artikelen")
    out = []
    for raw in items:
        name = _check_product_name(str(raw.get("name") or ""))
        try:
            quantity = int(raw.get("quantity") or 1)
        except (TypeError, ValueError):
            quantity = 0
        if not 1 <= quantity <= 99:
            raise HTTPException(400, "Het aantal is 1 tot 99")
        note = str(raw.get("note") or "").strip()
        if len(note) > 120:
            raise HTTPException(400, "Een opmerking is hoogstens 120 tekens")
        item_id = raw.get("id")
        out.append(
            {
                "id": int(item_id) if item_id is not None else None,
                "name": name,
                "quantity": quantity,
                "note": note,
                "has_photo": "photo_id" in raw,
                "photo_id": _check_photo(db, store, raw.get("photo_id")),
            }
        )
    return out


def _set_items(db: Session, lst: ShoppingList, items: list[dict]) -> None:
    """Replaces the items; an item that keeps its id keeps its marks (REQ-BE-192).

    Each item becomes the store's product with its name (REQ-BE-198). The photo the client sends
    is the product's photo: it changes the product when the item keeps its product or makes a new
    one, and a new item with a photo gives it to the existing product it names; an item that moves
    to another existing product leaves that product's photo alone, and a new item without a photo
    never removes one. The same product twice is merged into one item with the quantities added.
    """
    existing = {i.id: i for i in lst.items}
    keep: list[ShoppingItem] = []
    by_product: dict[int, ShoppingItem] = {}
    now = _now()
    for data in items:
        item = existing.get(data["id"]) if data["id"] is not None else None
        before = item.product_id if item is not None else None
        product, made = _product_for_item(db, lst.store, data["name"])
        same = made or product.id == before
        new_with_photo = item is None and data["photo_id"] is not None
        if data["has_photo"] and (same or new_with_photo):
            _set_product_photo(db, product, data["photo_id"])
        if product.id in by_product:  # REQ-BE-190: a product is on a list at most once
            first = by_product[product.id]
            first.quantity = min(99, first.quantity + data["quantity"])
            first.updated_at = now
            continue
        if item is None or item in keep:
            item = ShoppingItem(list_id=lst.id)
            db.add(item)
        changed = (item.product_id, item.quantity, item.note) != (product.id, data["quantity"], data["note"])
        item.position = len(keep)
        item.product_id, item.name, item.quantity, item.note = product.id, product.name, data["quantity"], data["note"]
        item.photo_id = None
        if changed or item.updated_at is None:
            item.updated_at = now
        keep.append(item)
        by_product[product.id] = item
    for item in list(lst.items):
        if item not in keep:
            db.delete(item)  # its marks go with it (ON DELETE CASCADE)
    db.flush()
    db.expire(lst, ["items"])


def create_list(db: Session, user, name: str, store: str, favourite: bool, items: list[dict]) -> ShoppingList:
    require_editor(user)
    store = _check_store(db, store)
    name = _check_name(db, name, store)
    checked = _check_items(db, store, items)
    lst = ShoppingList(name=name, store=store, favourite=bool(favourite), created_by_id=user.id)
    db.add(lst)
    db.flush()
    _set_items(db, lst, checked)
    db.commit()
    db.refresh(lst)
    return lst


def update_list(
    db: Session,
    user,
    lst: ShoppingList,
    name: str | None,
    favourite: bool | None,
    items: list[dict] | None,
) -> ShoppingList:
    require_editor(user)
    if name is not None:
        lst.name = _check_name(db, name, lst.store, exclude_id=lst.id)
    if favourite is not None:
        lst.favourite = bool(favourite)
    if items is not None:
        _set_items(db, lst, _check_items(db, lst.store, items))
    lst.updated_at = _now()
    db.commit()
    db.refresh(lst)
    return lst


def copy_list(db: Session, user, lst: ShoppingList) -> ShoppingList:
    require_editor(user)
    base = f"{lst.name} (kopie)"[:60]
    name, n = base, 2
    while db.query(ShoppingList).filter(ShoppingList.store == lst.store, ShoppingList.name == name).first():
        name = f"{lst.name[:50]} (kopie {n})"
        n += 1
    items = [{"id": None, "name": item_to_dict(i)["name"], "quantity": i.quantity, "note": i.note} for i in lst.items]
    return create_list(db, user, name, lst.store, False, items)


def delete_list(db: Session, user, lst: ShoppingList) -> None:
    require_editor(user)
    if attached_tasks(db, lst.id):
        raise HTTPException(400, ATTACHED)
    db.delete(lst)
    db.commit()


# --- photo store (REQ-BE-194) ---------------------------------------------------------------------


def refresh_photo_use(db: Session, photo_ids: set[int]) -> None:
    """A photo is unused from the moment no product and no store logo refers to it (REQ-BE-196)."""
    for pid in photo_ids:
        photo = db.get(ShoppingPhoto, pid)
        if photo is None:
            continue
        if _in_use(db, pid):
            photo.unused_since = None
        elif photo.unused_since is None:
            photo.unused_since = _now()


def save_photo(
    db: Session, store: str, data: bytes, source_url: str | None = None, side: int = PHOTO_SIDE
) -> ShoppingPhoto:
    """Stores a photo once per store: same address or same content reuses the stored one."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    store = _check_store(db, store)
    source_url = (source_url or "").strip() or None
    if source_url and len(source_url) > 2000:
        source_url = None
    if source_url:
        same = (
            db.query(ShoppingPhoto).filter(ShoppingPhoto.store == store, ShoppingPhoto.source_url == source_url).first()
        )
        if same:
            return same
    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(400, "Een foto is hoogstens 5 MB")
    digest = hashlib.sha256(data).hexdigest()
    same = db.query(ShoppingPhoto).filter(ShoppingPhoto.store == store, ShoppingPhoto.sha256 == digest).first()
    if same:
        if source_url and not same.source_url:
            same.source_url = source_url
            db.commit()
        return same
    try:
        image = Image.open(io.BytesIO(data))
        kind = image.format
        image = ImageOps.exif_transpose(image)
    except (UnidentifiedImageError, OSError) as exc:
        raise HTTPException(400, "Alleen JPEG-, PNG- en WebP-foto's") from exc
    if kind not in ("JPEG", "PNG", "WEBP"):
        raise HTTPException(400, "Alleen JPEG-, PNG- en WebP-foto's")
    image.thumbnail((side, side))
    alpha = image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info)
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    name = secrets.token_hex(16) + (".png" if alpha else ".jpg")
    out = PHOTO_DIR / name
    if alpha:
        image.save(out, "PNG", optimize=True)
    else:
        image.convert("RGB").save(out, "JPEG", quality=85)
    photo = ShoppingPhoto(
        store=store,
        file=name,
        sha256=digest,
        source_url=source_url,
        size_bytes=out.stat().st_size,
        created_at=_now(),
        unused_since=_now(),  # until a product or a store takes it
    )
    db.add(photo)
    db.commit()
    db.refresh(photo)
    return photo


def photo_path(name: str) -> Path:
    if "/" in name or "\\" in name or name.startswith("."):
        raise HTTPException(404, "Foto niet gevonden")
    path = PHOTO_DIR / name
    if not path.is_file():
        raise HTTPException(404, "Foto niet gevonden")
    return path


def photo_to_dict(photo: ShoppingPhoto) -> dict:
    return {"id": photo.id, "store": photo.store, "url": photo_url(photo)}


# --- known products (REQ-BE-195) -----------------------------------------------------------------


def suggestions(db: Session, store: str, text: str, list_id: int | None = None) -> list[dict]:
    """From the first character: names that start with the text first, then by name."""
    text = (text or "").strip().lower()
    if not text:
        return []
    on_list: set[int] = set()
    if list_id is not None:
        on_list = {r[0] for r in db.query(ShoppingItem.product_id).filter(ShoppingItem.list_id == list_id)}
    found = [p for p in products(db, store, text) if p.id not in on_list]
    found.sort(key=lambda p: (not p.name_key.startswith(text), p.name_key))
    return [
        {"product_id": p.id, "name": p.name, "photo_id": p.photo_id, "photo_url": photo_url(p.photo)}
        for p in found[:MAX_SUGGESTIONS]
    ]


# --- shopping tasks and marks (REQ-BE-191, REQ-BE-192) --------------------------------------------


def may_mark(task: Task, user) -> bool:
    return user.id in (task.person_id, task.created_by_id)


def _marks(db: Session, task_id: int, day: date) -> dict[int, str]:
    rows = db.query(ShoppingMark).filter(ShoppingMark.task_id == task_id, ShoppingMark.mark_date == day).all()
    return {m.item_id: m.state for m in rows}


def occurrence_fields(db: Session, task: Task, day: date) -> dict:
    """What the task lists show of a shopping task: its list and how many items are still open."""
    if not task.shopping_list_id:
        return {"shopping_list_id": None}
    lst = get_list(db, task.shopping_list_id)
    if lst is None:
        return {"shopping_list_id": None}
    marks = _marks(db, task.id, day)
    return {
        "shopping_list_id": lst.id,
        "shopping_open": sum(1 for i in lst.items if i.id not in marks),
        "created_by_id": task.created_by_id,
    }


def task_view(db: Session, task: Task, day: date, user) -> dict:
    lst = get_list(db, task.shopping_list_id) if task.shopping_list_id else None
    if lst is None:
        raise HTTPException(404, "Deze taak heeft geen boodschappenlijst")
    marks = _marks(db, task.id, day)
    person = db.get(Person, task.person_id) if task.person_id else None
    supported = person is not None and roles.role_of(person) == roles.SUPPORTED
    return {
        "task_id": task.id,
        "title": task.title,
        "person_id": task.person_id,
        "date": day.isoformat(),
        "display": "photos" if supported else "checklist",  # REQ-MOB-093 / REQ-MOB-096
        "can_mark": may_mark(task, user),
        "list": {"id": lst.id, "name": lst.name, "store": lst.store, "store_name": store_name(db, lst.store)},
        "items": [item_to_dict(i) | {"mark": marks.get(i.id)} for i in lst.items],
        "open_count": sum(1 for i in lst.items if i.id not in marks),
    }


def set_mark(db: Session, task: Task, item_id: int, day: date, state: str | None, user) -> None:
    if not may_mark(task, user):
        raise HTTPException(403, "Alleen wie de taak heeft of wie hem maakte kan afvinken")
    lst = get_list(db, task.shopping_list_id) if task.shopping_list_id else None
    if lst is None or item_id not in {i.id for i in lst.items}:
        raise HTTPException(404, "Artikel niet gevonden")
    if state is not None and state not in STATES:
        raise HTTPException(400, "Onbekende markering")
    mark = (
        db.query(ShoppingMark)
        .filter(ShoppingMark.task_id == task.id, ShoppingMark.item_id == item_id, ShoppingMark.mark_date == day)
        .first()
    )
    if state is None:
        if mark:
            db.delete(mark)
    elif mark:
        mark.state, mark.marked_by_id, mark.marked_at = state, user.id, _now()
    else:
        db.add(
            ShoppingMark(
                task_id=task.id, item_id=item_id, mark_date=day, state=state, marked_by_id=user.id, marked_at=_now()
            )
        )
    db.commit()


# --- clean-up (REQ-BE-196) ------------------------------------------------------------------------


def _unused_before(db: Session, days: int) -> list[ShoppingPhoto]:
    limit = _now() - timedelta(days=days)
    return (
        db.query(ShoppingPhoto)
        .filter(ShoppingPhoto.unused_since.is_not(None), ShoppingPhoto.unused_since <= limit)
        .all()
    )


def check_days(days: int) -> int:
    if not 1 <= days <= 3650:
        raise HTTPException(400, "Kies 1 tot 3650 dagen")
    return days


def photo_stats(db: Session, days: int) -> dict:
    days = check_days(days)
    count, size = db.query(func.count(ShoppingPhoto.id), func.coalesce(func.sum(ShoppingPhoto.size_bytes), 0)).one()
    old = [p for p in _unused_before(db, days) if not _in_use(db, p.id)]
    return {
        "count": count,
        "bytes": int(size),
        "days": days,
        "unused_count": len(old),
        "unused_bytes": sum(p.size_bytes or 0 for p in old),
    }


def _in_use(db: Session, photo_id: int) -> bool:
    return (
        db.query(ShoppingProduct.id).filter(ShoppingProduct.photo_id == photo_id).first() is not None
        or db.query(ShoppingStore.id).filter(ShoppingStore.logo_photo_id == photo_id).first() is not None
    )


def cleanup(db: Session, days: int) -> dict:
    """Deletes the photos no product or logo has used for `days` days; a photo in use is never deleted."""
    days = check_days(days)
    removed, size = 0, 0
    for photo in _unused_before(db, days):
        if _in_use(db, photo.id):  # safety net: unused_since should already be None
            photo.unused_since = None
            continue
        (PHOTO_DIR / photo.file).unlink(missing_ok=True)
        removed += 1
        size += photo.size_bytes or 0
        db.delete(photo)
    db.commit()
    return {"removed": removed, "bytes": size}
