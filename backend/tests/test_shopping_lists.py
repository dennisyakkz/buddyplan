"""REQ-BE-190 .. 199: shopping lists, stores and products, shopping tasks, the photo store and its clean-up."""

import io
import uuid
from datetime import UTC, date, datetime, timedelta

from PIL import Image

from app.database import SessionLocal
from app.models import ShoppingPhoto
from app.services import shopping

TODAY = date.today()
TOMORROW = TODAY + timedelta(days=1)


def image_bytes(width=200, height=100, color=(200, 30, 30), kind="PNG") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), color).save(out, kind)
    return out.getvalue()


def uniq(name="Lijst") -> str:
    return f"{name} {uuid.uuid4().hex[:6]}"


def make_list(client, headers, items=None, store="ah", name=None, favourite=False):
    items = [{"name": "Melk"}, {"name": "Brood", "quantity": 2, "note": "bruin"}] if items is None else items
    response = client.post(
        "/api/shopping/lists",
        headers=headers,
        json={"name": name or uniq(), "store": store, "favourite": favourite, "items": items},
    )
    assert response.status_code == 200, response.text
    return response.json()


def upload(client, headers, data, store="ah", source_url=None):
    form = {"store": store}
    if source_url:
        form["source_url"] = source_url
    return client.post(
        "/api/shopping/photos", headers=headers, data=form, files={"file": ("foto.png", data, "image/png")}
    )


def shopping_task(client, headers, person_id, list_id, repeat="once", title="Boodschappen doen"):
    response = client.post(
        f"/api/tasks?person_id={person_id}",
        headers=headers,
        json={"title": title, "anchor_date": TODAY.isoformat(), "repeat_type": repeat, "shopping_list_id": list_id},
    )
    assert response.status_code == 200, response.text
    return response.json()


# --- lists (REQ-BE-190) ---------------------------------------------------------------------------


def test_store_list(client, admin_headers):
    stores = client.get("/api/shopping/stores", headers=admin_headers).json()
    by_id = {s["id"]: s for s in stores}
    # the first stores come first; stores added by other tests follow
    assert [s["name"] for s in stores][:5] == ["Albert Heijn", "Jumbo", "Vomar", "Aldi", "Andere winkel"]
    assert by_id["ah"]["search_url"] == "https://www.ah.nl/zoeken?query={q}"
    assert by_id["jumbo"]["search_url"] == "https://www.jumbo.com/producten/?searchTerms={q}"
    assert by_id["vomar"]["search_url"] == "https://www.vomar.nl/zoeken?q={q}"
    assert by_id["aldi"]["search_url"] == "https://www.aldi.nl/zoeken.html?query={q}"
    assert by_id["other"]["search_url"] is None


def test_list_crud(client, family):
    headers = family["mum_headers"]
    lst = make_list(client, headers)
    assert [i["name"] for i in lst["items"]] == ["Melk", "Brood"]
    assert lst["items"][1]["product_id"]
    assert lst["items"][1] | {"id": 0, "product_id": 0} == {
        "id": 0,
        "product_id": 0,
        "name": "Brood",
        "quantity": 2,
        "note": "bruin",
        "photo_id": None,
        "photo_url": None,
    }
    milk, bread = lst["items"]
    response = client.put(
        f"/api/shopping/lists/{lst['id']}",
        headers=family["dad_headers"],
        json={"name": "Weekend", "items": [bread, {"name": "Kaas"}, milk | {"quantity": 3}]},
    )
    assert response.status_code == 200, response.text
    changed = response.json()
    assert changed["name"] == "Weekend"
    assert [(i["name"], i["quantity"]) for i in changed["items"]] == [("Brood", 2), ("Kaas", 1), ("Melk", 3)]
    assert changed["items"][0]["id"] == bread["id"]  # kept items keep their id

    copy = client.post(f"/api/shopping/lists/{lst['id']}/copy", headers=headers).json()
    assert copy["name"] == "Weekend (kopie)"
    assert [i["name"] for i in copy["items"]] == ["Brood", "Kaas", "Melk"]
    assert client.delete(f"/api/shopping/lists/{copy['id']}", headers=headers).status_code == 200
    assert client.get(f"/api/shopping/lists/{copy['id']}", headers=headers).status_code == 404
    client.delete(f"/api/shopping/lists/{lst['id']}", headers=headers)


def test_list_limits(client, family):
    headers = family["mum_headers"]
    cases = [
        ({"name": "", "store": "ah"}, "naam van 1 tot 60"),
        ({"name": "x" * 61, "store": "ah"}, "naam van 1 tot 60"),
        ({"name": uniq(), "store": "lidl"}, "Kies een winkel"),
        ({"name": uniq(), "store": "ah", "items": [{"name": "x"}] * 31}, "hoogstens 30"),
        ({"name": uniq(), "store": "ah", "items": [{"name": ""}]}, "1 tot 80"),
        ({"name": uniq(), "store": "ah", "items": [{"name": "Melk", "quantity": 100}]}, "1 tot 99"),
        ({"name": uniq(), "store": "ah", "items": [{"name": "Melk", "note": "x" * 121}]}, "120 tekens"),
    ]
    for body, message in cases:
        response = client.post("/api/shopping/lists", headers=headers, json=body)
        assert response.status_code == 400, body
        assert message in response.json()["detail"]
    name = uniq()
    make_list(client, headers, name=name)
    response = client.post("/api/shopping/lists", headers=headers, json={"name": name.upper(), "store": "ah"})
    assert response.status_code == 400
    assert "Er is al een lijst" in response.json()["detail"]
    make_list(client, headers, name=name, store="jumbo")  # unique per store only


def test_supported_cannot_edit_lists(client, family):
    headers = family["child_headers"]
    response = client.post("/api/shopping/lists", headers=headers, json={"name": uniq(), "store": "ah"})
    assert response.status_code == 403
    lst = make_list(client, family["mum_headers"])
    assert client.put(f"/api/shopping/lists/{lst['id']}", headers=headers, json={"name": "x"}).status_code == 403
    assert client.delete(f"/api/shopping/lists/{lst['id']}", headers=headers).status_code == 403
    assert upload(client, headers, image_bytes()).status_code == 403


def test_favourites_first(client, family):
    headers = family["mum_headers"]
    plain = make_list(client, headers, store="ah")
    fav = make_list(client, headers, store="aldi", favourite=True)
    ids = [lst["id"] for lst in client.get("/api/shopping/lists", headers=headers).json()]
    assert ids.index(fav["id"]) < ids.index(plain["id"])


def test_attached_list_not_deleted(client, family):
    lst = make_list(client, family["mum_headers"])
    shopping_task(client, family["mum_headers"], family["child"]["id"], lst["id"])
    response = client.delete(f"/api/shopping/lists/{lst['id']}", headers=family["mum_headers"])
    assert response.status_code == 400
    assert response.json()["detail"] == "Deze lijst hoort nog bij een taak"


# --- shopping tasks (REQ-BE-191) ------------------------------------------------------------------


def test_attach_list_to_tasks(client, family):
    lst = make_list(client, family["mum_headers"])
    a = shopping_task(client, family["mum_headers"], family["child"]["id"], lst["id"])
    b = shopping_task(client, family["dad_headers"], family["dad"]["id"], lst["id"])
    detail = client.get(f"/api/shopping/lists/{lst['id']}", headers=family["mum_headers"]).json()
    assert {t["id"] for t in detail["tasks"]} == {a["id"], b["id"]}
    response = client.post(
        f"/api/tasks?person_id={family['child']['id']}",
        headers=family["mum_headers"],
        json={"title": "x", "anchor_date": TODAY.isoformat(), "shopping_list_id": 999999},
    )
    assert response.status_code == 400


def test_list_change_shows_in_tasks(client, family):
    lst = make_list(client, family["mum_headers"])
    a = shopping_task(client, family["mum_headers"], family["child"]["id"], lst["id"])
    b = shopping_task(client, family["mum_headers"], family["mum"]["id"], lst["id"])
    client.put(
        f"/api/shopping/lists/{lst['id']}",
        headers=family["mum_headers"],
        json={"items": lst["items"] + [{"name": "Eieren"}]},
    )
    for task in (a, b):
        view = client.get(f"/api/shopping/tasks/{task['id']}", headers=family["mum_headers"]).json()
        assert [i["name"] for i in view["items"]] == ["Melk", "Brood", "Eieren"]


def test_detach_keeps_list(client, family):
    lst = make_list(client, family["mum_headers"])
    task = shopping_task(client, family["mum_headers"], family["child"]["id"], lst["id"])
    body = {"title": task["title"], "anchor_date": TODAY.isoformat(), "shopping_list_id": None}
    response = client.put(f"/api/tasks/{task['id']}", headers=family["mum_headers"], json=body)
    assert response.status_code == 200
    assert response.json()["shopping_list_id"] is None
    assert client.get(f"/api/shopping/lists/{lst['id']}", headers=family["mum_headers"]).status_code == 200
    # an update without the field (older apps) keeps the list
    shopping_task_b = shopping_task(client, family["mum_headers"], family["child"]["id"], lst["id"])
    body = {"title": "Anders", "anchor_date": TODAY.isoformat()}
    response = client.put(f"/api/tasks/{shopping_task_b['id']}", headers=family["mum_headers"], json=body)
    assert response.json()["shopping_list_id"] == lst["id"]


def test_task_creator_stored(client, family):
    lst = make_list(client, family["mum_headers"])
    task = shopping_task(client, family["dad_headers"], family["child"]["id"], lst["id"])
    assert task["created_by_id"] == family["dad"]["id"]


# --- marks (REQ-BE-192) ---------------------------------------------------------------------------


def mark(client, headers, task_id, item_id, state, day=TODAY):
    return client.put(
        f"/api/shopping/tasks/{task_id}/items/{item_id}?date={day.isoformat()}", headers=headers, json={"state": state}
    )


def test_marks_by_person_and_creator(client, family):
    lst = make_list(client, family["mum_headers"])
    task = shopping_task(client, family["mum_headers"], family["child"]["id"], lst["id"])
    milk, bread = lst["items"]
    assert mark(client, family["child_headers"], task["id"], milk["id"], "picked").status_code == 200
    assert mark(client, family["mum_headers"], task["id"], bread["id"], "missing").status_code == 200
    response = mark(client, family["dad_headers"], task["id"], bread["id"], "picked")  # caregiver, not creator
    assert response.status_code == 403
    view = client.get(f"/api/shopping/tasks/{task['id']}", headers=family["dad_headers"]).json()
    assert view["can_mark"] is False
    assert view["display"] == "photos"
    assert [i["mark"] for i in view["items"]] == ["picked", "missing"]
    assert view["open_count"] == 0
    own = shopping_task(client, family["dad_headers"], family["dad"]["id"], lst["id"])
    assert client.get(f"/api/shopping/tasks/{own['id']}", headers=family["dad_headers"]).json()["display"] == (
        "checklist"
    )


def test_marks_per_occurrence_and_task(client, family):
    lst = make_list(client, family["mum_headers"])
    daily = shopping_task(client, family["mum_headers"], family["child"]["id"], lst["id"], repeat="daily")
    other = shopping_task(client, family["mum_headers"], family["child"]["id"], lst["id"])
    milk = lst["items"][0]
    mark(client, family["child_headers"], daily["id"], milk["id"], "picked")
    today = client.get(f"/api/shopping/tasks/{daily['id']}?date={TODAY}", headers=family["mum_headers"]).json()
    tomorrow = client.get(f"/api/shopping/tasks/{daily['id']}?date={TOMORROW}", headers=family["mum_headers"]).json()
    second = client.get(f"/api/shopping/tasks/{other['id']}?date={TODAY}", headers=family["mum_headers"]).json()
    assert (today["open_count"], tomorrow["open_count"], second["open_count"]) == (1, 2, 2)
    rows = client.get(
        f"/api/mobile/tasks?start={TODAY}&end={TOMORROW}&person_id={family['child']['id']}",
        headers=family["mum_headers"],
    ).json()
    opens = {(r["id"], r["date"]): r.get("shopping_open") for r in rows}
    assert opens[(str(daily["id"]), TODAY.isoformat())] == 1
    assert opens[(str(daily["id"]), TOMORROW.isoformat())] == 2


def test_mark_undo(client, family):
    lst = make_list(client, family["mum_headers"])
    task = shopping_task(client, family["mum_headers"], family["child"]["id"], lst["id"])
    milk = lst["items"][0]
    mark(client, family["child_headers"], task["id"], milk["id"], "picked")
    view = mark(client, family["child_headers"], task["id"], milk["id"], None).json()
    assert view["items"][0]["mark"] is None
    assert view["open_count"] == 2
    assert mark(client, family["child_headers"], task["id"], milk["id"], "gekocht").status_code == 400


def test_removed_item_drops_marks(client, family):
    lst = make_list(client, family["mum_headers"])
    task = shopping_task(client, family["mum_headers"], family["child"]["id"], lst["id"])
    milk, bread = lst["items"]
    mark(client, family["child_headers"], task["id"], milk["id"], "picked")
    client.put(f"/api/shopping/lists/{lst['id']}", headers=family["mum_headers"], json={"items": [bread]})
    view = client.get(f"/api/shopping/tasks/{task['id']}", headers=family["mum_headers"]).json()
    assert [(i["name"], i["mark"]) for i in view["items"]] == [("Brood", None)]
    client.put(f"/api/shopping/lists/{lst['id']}", headers=family["mum_headers"], json={"items": [bread, milk]})
    view = client.get(f"/api/shopping/tasks/{task['id']}", headers=family["mum_headers"]).json()
    assert [i["mark"] for i in view["items"]] == [None, None]  # milk came back as a new item
    assert mark(client, family["child_headers"], task["id"], milk["id"], "picked").status_code == 404


def test_marks_do_not_complete(client, family):
    lst = make_list(client, family["mum_headers"])
    task = shopping_task(client, family["mum_headers"], family["child"]["id"], lst["id"])
    for item in lst["items"]:
        mark(client, family["child_headers"], task["id"], item["id"], "picked")
    rows = client.get(f"/api/tasks?date={TODAY}&person_id={family['child']['id']}", headers=family["mum_headers"])
    by_id = {r["id"]: r for r in rows.json()}
    assert by_id[task["id"]]["completed"] is False


# --- photo store (REQ-BE-194) ---------------------------------------------------------------------


def test_photo_scaled(client, family):
    response = upload(client, family["mum_headers"], image_bytes(2000, 1000, (1, 2, 3)))
    assert response.status_code == 200, response.text
    photo = client.get(response.json()["url"], headers=family["child_headers"])
    assert photo.status_code == 200
    assert max(Image.open(io.BytesIO(photo.content)).size) == 1024
    webp = upload(client, family["mum_headers"], image_bytes(50, 50, (9, 9, 9), kind="WEBP"))
    assert webp.status_code == 200
    bad = upload(client, family["mum_headers"], b"geen foto")
    assert bad.status_code == 400


def test_photo_dedup_by_content(client, family):
    data = image_bytes(120, 120, (4, 5, 6))
    a = upload(client, family["mum_headers"], data).json()
    b = upload(client, family["dad_headers"], data).json()
    c = upload(client, family["mum_headers"], data, store="jumbo").json()
    assert a["id"] == b["id"]
    assert c["id"] != a["id"]  # per store


def test_photo_dedup_by_address(client, family):
    url = f"https://example.org/melk-{uuid.uuid4().hex}.png"
    a = upload(client, family["mum_headers"], image_bytes(120, 120, (7, 8, 9)), source_url=url).json()
    b = upload(client, family["mum_headers"], image_bytes(120, 120, (10, 11, 12)), source_url=url).json()
    assert a["id"] == b["id"]


def test_photo_needs_login(client, family):
    url = upload(client, family["mum_headers"], image_bytes(60, 60, (13, 14, 15))).json()["url"]
    assert client.get(url).status_code == 401
    assert client.get("/api/shopping/photos/..%2Fsecret", headers=family["mum_headers"]).status_code == 404


def test_photo_stays_with_product(client, family):
    """Deleting a list never deletes a photo; the product keeps it in use (REQ-BE-194, REQ-BE-196)."""
    name = uniq("Kaas")
    photo = upload(client, family["mum_headers"], image_bytes(60, 60, (16, 17, 18))).json()
    lst = make_list(client, family["mum_headers"], items=[{"name": name, "photo_id": photo["id"]}])
    assert lst["items"][0]["photo_url"] == photo["url"]
    client.delete(f"/api/shopping/lists/{lst['id']}", headers=family["mum_headers"])
    assert client.get(photo["url"], headers=family["mum_headers"]).status_code == 200
    with SessionLocal() as db:
        assert db.get(ShoppingPhoto, photo["id"]).unused_since is None
    # a photo of another store is refused on an item
    response = client.post(
        "/api/shopping/lists",
        headers=family["mum_headers"],
        json={"name": uniq(), "store": "vomar", "items": [{"name": name, "photo_id": photo["id"]}]},
    )
    assert response.status_code == 400


def test_replaced_product_photo_unused(client, family):
    headers = family["mum_headers"]
    first = upload(client, headers, image_bytes(60, 60, (40, 41, 42))).json()
    second = upload(client, headers, image_bytes(60, 60, (43, 44, 45))).json()
    lst = make_list(client, headers, items=[{"name": uniq("Jam"), "photo_id": first["id"]}])
    item = lst["items"][0]
    client.put(f"/api/shopping/lists/{lst['id']}", headers=headers, json={"items": [item | {"photo_id": second["id"]}]})
    with SessionLocal() as db:
        assert db.get(ShoppingPhoto, first["id"]).unused_since is not None
        assert db.get(ShoppingPhoto, second["id"]).unused_since is None


# --- known products (REQ-BE-195) ------------------------------------------------------------------


def suggest(client, headers, store, text, list_id=None):
    url = f"/api/shopping/suggestions?store={store}&q={text}" + (f"&list_id={list_id}" if list_id else "")
    response = client.get(url, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_suggestions(client, family):
    headers = family["mum_headers"]
    word = uuid.uuid4().hex[:6]
    photo = upload(client, headers, image_bytes(60, 60, (19, 20, 21))).json()
    make_list(client, headers, items=[{"name": f"Halfvolle {word}", "photo_id": photo["id"]}])
    make_list(client, headers, items=[{"name": f"{word} volle"}, {"name": f"halfvolle {word}"}])
    make_list(client, headers, store="jumbo", items=[{"name": f"Jumbo {word}"}])
    for i in range(12):
        make_list(client, headers, store="aldi", items=[{"name": f"{word} {i:02d}"}])
    got = suggest(client, headers, "ah", word)
    # one product per name (ignoring case); names that start with the text first
    assert [s["name"] for s in got] == [f"{word} volle", f"Halfvolle {word}"]
    assert got[1]["photo_url"] == photo["url"] and got[1]["product_id"]
    assert len(suggest(client, headers, "aldi", word)) == 10
    assert suggest(client, headers, "ah", "") == []
    assert suggest(client, headers, "ah", word[0])  # from the first character on


def test_suggestions_leave_out_list(client, family):
    headers = family["mum_headers"]
    word = uuid.uuid4().hex[:6]
    lst = make_list(client, headers, items=[{"name": f"Appel {word}"}, {"name": f"Peer {word}"}])
    other = make_list(client, headers, items=[{"name": f"Kiwi {word}"}])
    names = [s["name"] for s in suggest(client, headers, "ah", word, other["id"])]
    assert names == [f"Appel {word}", f"Peer {word}"]
    assert [s["name"] for s in suggest(client, headers, "ah", word, lst["id"])] == [f"Kiwi {word}"]


# --- clean-up (REQ-BE-196) ------------------------------------------------------------------------


def _age(photo_id, days):
    with SessionLocal() as db:
        db.get(ShoppingPhoto, photo_id).unused_since = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=days)
        db.commit()


def test_cleanup_preview(client, admin_headers, family):
    before = client.get("/api/admin/shopping-photos?days=365", headers=admin_headers).json()
    photo = upload(client, family["mum_headers"], image_bytes(70, 70, (22, 23, 24))).json()
    _age(photo["id"], 400)
    after = client.get("/api/admin/shopping-photos?days=365", headers=admin_headers).json()
    assert after["count"] == before["count"] + 1
    assert after["unused_count"] == before["unused_count"] + 1
    assert after["unused_bytes"] > before["unused_bytes"]
    assert client.get("/api/admin/shopping-photos?days=0", headers=admin_headers).status_code == 400


def test_cleanup_deletes_only_unused(client, admin_headers, family):
    old = upload(client, family["mum_headers"], image_bytes(70, 70, (25, 26, 27))).json()
    recent = upload(client, family["mum_headers"], image_bytes(70, 70, (28, 29, 30))).json()
    used = upload(client, family["mum_headers"], image_bytes(70, 70, (31, 32, 33))).json()
    make_list(client, family["mum_headers"], items=[{"name": uniq("Thee"), "photo_id": used["id"]}])
    _age(old["id"], 200)
    _age(recent["id"], 100)
    _age(used["id"], 500)  # wrongly marked unused: still never deleted
    response = client.post("/api/admin/shopping-photos/cleanup", headers=admin_headers, json={"days": 180})
    assert response.status_code == 200
    assert response.json()["removed"] >= 1
    with SessionLocal() as db:
        assert db.get(ShoppingPhoto, old["id"]) is None
        assert db.get(ShoppingPhoto, recent["id"]) is not None
        assert db.get(ShoppingPhoto, used["id"]) is not None
    assert client.get(old["url"], headers=family["mum_headers"]).status_code == 404
    assert client.get(used["url"], headers=family["mum_headers"]).status_code == 200


def test_cleanup_admin_only(client, family):
    assert client.get("/api/admin/shopping-photos", headers=family["mum_headers"]).status_code == 403
    response = client.post("/api/admin/shopping-photos/cleanup", headers=family["mum_headers"], json={"days": 180})
    assert response.status_code == 403
    assert shopping.check_days(180) == 180


# --- website (REQ-BE-197) -------------------------------------------------------------------------


def browser_for(person):
    from fastapi.testclient import TestClient

    from app.main import app

    browser = TestClient(app, follow_redirects=False)
    response = browser.post("/login", data={"username": person["username"], "password": "geheim-123"})
    assert response.status_code in (302, 303), response.text
    return browser


def test_lists_page(client, family):
    browser = browser_for(family["mum"])
    page = browser.get("/boodschappen")
    assert page.status_code == 200
    assert "<h1>Boodschappenlijsten</h1>" in page.text
    assert 'id="shopping-link"' in page.text  # in the personal menu
    admin_nav = browser_for(family["mum"]).get("/admin/media")
    assert admin_nav.status_code == 303  # 'Media' is for administrators only


def test_lists_page_refuses_supported(client, family):
    page = browser_for(family["child"]).get("/boodschappen")
    assert page.status_code == 303
    assert page.headers["location"] == "/dashboard"


def test_lists_page_forms(client, family):
    """The page's script works with the session cookie on the same API as the app."""
    browser = browser_for(family["dad"])
    script = browser.get(browser.get("/boodschappen").text.split('src="')[-1].split('"')[0])
    assert script.status_code == 200
    for endpoint in ("/api/shopping/lists", "/api/shopping/suggestions", "/api/shopping/photos", "/copy"):
        assert endpoint in script.text
    created = browser.post("/api/shopping/lists", json={"name": uniq(), "store": "vomar", "items": [{"name": "Thee"}]})
    assert created.status_code == 200, created.text
    lst = created.json()
    changed = browser.put(f"/api/shopping/lists/{lst['id']}", json={"items": lst["items"] + [{"name": "Koek"}]})
    assert [i["name"] for i in changed.json()["items"]] == ["Thee", "Koek"]
    assert browser.delete(f"/api/shopping/lists/{lst['id']}").status_code == 200
