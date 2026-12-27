"""Shopping lists, shopping tasks, the photo store and its clean-up (REQ-BE-190 .. 197)."""

import hashlib
import io
import secrets
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import DATA_DIR
from app.models import Person, ShoppingItem, ShoppingList, ShoppingMark, ShoppingPhoto, Task
from app.services import roles

PHOTO_DIR = DATA_DIR / "shopping-photos"
MAX_PHOTO_BYTES = 5 * 1024 * 1024
PHOTO_SIDE = 1024
MAX_ITEMS = 30
MAX_SUGGESTIONS = 10
STATES = ("picked", "missing")

# REQ-BE-193: the backend only hands out the addresses; it never contacts a store itself
STORES = [
    {"id": "ah", "name": "Albert Heijn", "search_url": "https://www.ah.nl/zoeken?query={q}"},
    {"id": "jumbo", "name": "Jumbo", "search_url": "https://www.jumbo.com/producten/?searchTerms={q}"},
    {"id": "vomar", "name": "Vomar", "search_url": "https://www.vomar.nl/zoeken?q={q}"},
    {"id": "aldi", "name": "Aldi", "search_url": "https://www.aldi.nl/zoeken.html?query={q}"},
    {"id": "other", "name": "Andere winkel", "search_url": None},
]
STORE_IDS = {s["id"] for s in STORES}
STORE_NAMES = {s["id"]: s["name"] for s in STORES}

NO_RIGHTS = "Geen rechten om boodschappenlijsten te beheren"
ATTACHED = "Deze lijst hoort nog bij een taak"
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


# --- lists (REQ-BE-190) ---------------------------------------------------------------------------


def photo_url(photo: ShoppingPhoto | None) -> str | None:
    return f"/api/shopping/photos/{photo.file}" if photo else None


def item_to_dict(item: ShoppingItem) -> dict:
    return {
        "id": item.id,
        "name": item.name,
        "quantity": item.quantity,
        "note": item.note or "",
        "photo_id": item.photo_id,
        "photo_url": photo_url(item.photo),
    }


def attached_tasks(db: Session, list_id: int) -> list[Task]:
    return db.query(Task).filter(Task.shopping_list_id == list_id).order_by(Task.anchor_date, Task.id).all()


def list_to_dict(db: Session, lst: ShoppingList, with_items: bool = True) -> dict:
    names = {p.id: p.name for p in db.query(Person.id, Person.name)}
    out = {
        "id": lst.id,
        "name": lst.name,
        "store": lst.store,
        "store_name": STORE_NAMES.get(lst.store, lst.store),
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
    order = {s["id"]: i for i, s in enumerate(STORES)}
    return sorted(q.all(), key=lambda lst: (not lst.favourite, order.get(lst.store, 99), lst.name.lower()))


def _check_name(db: Session, name: str, store: str, exclude_id: int | None = None) -> str:
    name = (name or "").strip()
    if not 1 <= len(name) <= 60:
        raise HTTPException(400, "Een lijst heeft een naam van 1 tot 60 tekens")
    q = db.query(ShoppingList).filter(ShoppingList.store == store, func.lower(ShoppingList.name) == name.lower())
    if exclude_id is not None:
        q = q.filter(ShoppingList.id != exclude_id)
    if q.first():
        raise HTTPException(400, f"Er is al een lijst '{name}' voor {STORE_NAMES.get(store, store)}")
    return name


def _check_store(store: str) -> str:
    if store not in STORE_IDS:
        raise HTTPException(400, "Kies een winkel")
    return store


def _check_items(db: Session, store: str, items: list[dict]) -> list[dict]:
    if len(items) > MAX_ITEMS:
        raise HTTPException(400, f"Een lijst heeft hoogstens {MAX_ITEMS} artikelen")
    out = []
    for raw in items:
        name = str(raw.get("name") or "").strip()
        if not 1 <= len(name) <= 80:
            raise HTTPException(400, "Een artikel heeft een naam van 1 tot 80 tekens")
        try:
            quantity = int(raw.get("quantity") or 1)
        except (TypeError, ValueError):
            quantity = 0
        if not 1 <= quantity <= 99:
            raise HTTPException(400, "Het aantal is 1 tot 99")
        note = str(raw.get("note") or "").strip()
        if len(note) > 120:
            raise HTTPException(400, "Een opmerking is hoogstens 120 tekens")
        photo_id = raw.get("photo_id")
        if photo_id is not None:
            photo = db.get(ShoppingPhoto, int(photo_id))
            if photo is None or photo.store != store:
                raise HTTPException(400, "Foto niet gevonden")
            photo_id = photo.id
        item_id = raw.get("id")
        out.append(
            {
                "id": int(item_id) if item_id is not None else None,
                "name": name,
                "quantity": quantity,
                "note": note,
                "photo_id": photo_id,
            }
        )
    return out


def _set_items(db: Session, lst: ShoppingList, items: list[dict]) -> None:
    """Replaces the items; an item that keeps its id keeps its marks (REQ-BE-192)."""
    before = {i.photo_id for i in lst.items if i.photo_id}
    existing = {i.id: i for i in lst.items}
    keep: list[ShoppingItem] = []
    now = _now()
    for pos, data in enumerate(items):
        item = existing.get(data["id"]) if data["id"] is not None else None
        if item is None:
            item = ShoppingItem(list_id=lst.id)
            db.add(item)
        changed = (item.name, item.quantity, item.note, item.photo_id) != (
            data["name"],
            data["quantity"],
            data["note"],
            data["photo_id"],
        )
        item.position = pos
        item.name, item.quantity, item.note, item.photo_id = (
            data["name"],
            data["quantity"],
            data["note"],
            data["photo_id"],
        )
        if changed or item.updated_at is None:
            item.updated_at = now
        keep.append(item)
    for item in list(lst.items):
        if item not in keep:
            db.delete(item)  # its marks go with it (ON DELETE CASCADE)
    db.flush()
    db.expire(lst, ["items"])
    after = {i.photo_id for i in lst.items if i.photo_id}
    refresh_photo_use(db, before | after)


def create_list(db: Session, user, name: str, store: str, favourite: bool, items: list[dict]) -> ShoppingList:
    require_editor(user)
    store = _check_store(store)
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
    items = [
        {"id": None, "name": i.name, "quantity": i.quantity, "note": i.note, "photo_id": i.photo_id} for i in lst.items
    ]
    return create_list(db, user, name, lst.store, False, items)


def delete_list(db: Session, user, lst: ShoppingList) -> None:
    require_editor(user)
    if attached_tasks(db, lst.id):
        raise HTTPException(400, ATTACHED)
    photos = {i.photo_id for i in lst.items if i.photo_id}
    db.delete(lst)
    db.flush()
    refresh_photo_use(db, photos)
    db.commit()


# --- photo store (REQ-BE-194) ---------------------------------------------------------------------


def refresh_photo_use(db: Session, photo_ids: set[int]) -> None:
    """A photo is unused from the moment no item refers to it (REQ-BE-196)."""
    for pid in photo_ids:
        photo = db.get(ShoppingPhoto, pid)
        if photo is None:
            continue
        used = db.query(ShoppingItem.id).filter(ShoppingItem.photo_id == pid).first() is not None
        if used:
            photo.unused_since = None
        elif photo.unused_since is None:
            photo.unused_since = _now()


def save_photo(db: Session, store: str, data: bytes, source_url: str | None = None) -> ShoppingPhoto:
    """Stores a photo once per store: same address or same content reuses the stored one."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    store = _check_store(store)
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
    image.thumbnail((PHOTO_SIDE, PHOTO_SIDE))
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
        unused_since=_now(),  # until an item takes it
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


# --- earlier products (REQ-BE-195) ----------------------------------------------------------------


def suggestions(db: Session, store: str, text: str) -> list[dict]:
    text = (text or "").strip().lower()
    if len(text) < 2:
        return []
    rows = (
        db.query(ShoppingItem)
        .join(ShoppingList, ShoppingItem.list_id == ShoppingList.id)
        .filter(ShoppingList.store == store, func.lower(ShoppingItem.name).contains(text, autoescape=True))
        .order_by(ShoppingItem.updated_at.desc(), ShoppingItem.id.desc())
        .all()
    )
    seen: set[str] = set()
    out = []
    for item in rows:
        key = item.name.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": item.name, "photo_id": item.photo_id, "photo_url": photo_url(item.photo)})
        if len(out) == MAX_SUGGESTIONS:
            break
    return out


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
        "list": {"id": lst.id, "name": lst.name, "store": lst.store, "store_name": STORE_NAMES.get(lst.store)},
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
    return db.query(ShoppingItem.id).filter(ShoppingItem.photo_id == photo_id).first() is not None


def cleanup(db: Session, days: int) -> dict:
    """Deletes the photos no item has used for `days` days; a photo in use is never deleted."""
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
