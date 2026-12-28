"""REQ-BE-193, REQ-BE-198, REQ-BE-199: stores managed by administrators and products per store."""

import importlib.util
import uuid
from pathlib import Path

import sqlalchemy as sa

from app.database import SessionLocal
from app.models import ShoppingPhoto
from tests.test_shopping_lists import browser_for, image_bytes, make_list, uniq, upload


def store_name() -> str:
    return f"Winkel {uuid.uuid4().hex[:6]}"


def new_store(client, admin_headers, **fields):
    response = client.post("/api/shopping/stores", headers=admin_headers, json={"name": store_name()} | fields)
    assert response.status_code == 200, response.text
    return response.json()


def new_product(client, headers, store="ah", name=None, **fields):
    response = client.post(
        f"/api/shopping/stores/{store}/products", headers=headers, json={"name": name or uniq("Product")} | fields
    )
    assert response.status_code == 200, response.text
    return response.json()


# --- stores (REQ-BE-193) --------------------------------------------------------------------------


def test_first_stores(client, family):
    stores = client.get("/api/shopping/stores", headers=family["child_headers"]).json()
    by_id = {s["id"]: s for s in stores}
    assert [by_id[k]["name"] for k in ("ah", "jumbo", "vomar", "aldi", "other")] == [
        "Albert Heijn",
        "Jumbo",
        "Vomar",
        "Aldi",
        "Andere winkel",
    ]
    assert by_id["other"]["search_url"] is None
    assert {"logo_url", "product_count", "list_count"} <= set(by_id["ah"])


def test_store_admin_only(client, family, admin_headers):
    for headers in (family["mum_headers"], family["child_headers"]):
        assert client.post("/api/shopping/stores", headers=headers, json={"name": store_name()}).status_code == 403
        assert client.put("/api/shopping/stores/ah", headers=headers, json={"name": "X"}).status_code == 403
        assert client.delete("/api/shopping/stores/other", headers=headers).status_code == 403
    files = {"file": ("logo.png", image_bytes(300, 300), "image/png")}
    assert client.post("/api/shopping/stores/ah/logo", headers=family["mum_headers"], files=files).status_code == 403


def test_store_crud(client, admin_headers):
    store = new_store(client, admin_headers, search_url="https://www.winkel.example/zoek?q={q}")
    assert store["search_url"] == "https://www.winkel.example/zoek?q={q}"
    assert store["id"] in {s["id"] for s in client.get("/api/shopping/stores", headers=admin_headers).json()}
    name = store_name()
    changed = client.put(f"/api/shopping/stores/{store['id']}", headers=admin_headers, json={"name": name})
    assert changed.json()["name"] == name
    assert changed.json()["search_url"] == store["search_url"]  # left out: kept
    cleared = client.put(f"/api/shopping/stores/{store['id']}", headers=admin_headers, json={"search_url": ""})
    assert cleared.json()["search_url"] is None
    assert client.delete(f"/api/shopping/stores/{store['id']}", headers=admin_headers).status_code == 200


def test_store_checks(client, admin_headers):
    for bad in (
        {"name": ""},
        {"name": "x" * 41},
        {"name": "albert heijn"},  # unique, ignoring case
        {"name": store_name(), "search_url": "http://www.winkel.example/?q={q}"},
        {"name": store_name(), "search_url": "https://www.winkel.example/zoeken"},
    ):
        response = client.post("/api/shopping/stores", headers=admin_headers, json=bad)
        assert response.status_code == 400, bad


def test_store_with_lists_not_deleted(client, admin_headers, family):
    store = new_store(client, admin_headers)
    product = new_product(client, family["mum_headers"], store["id"])
    lst = make_list(client, family["mum_headers"], store=store["id"], items=[{"name": "Thee"}])
    response = client.delete(f"/api/shopping/stores/{store['id']}", headers=admin_headers)
    assert response.status_code == 400
    assert response.json()["detail"] == "Deze winkel heeft nog boodschappenlijsten"
    client.delete(f"/api/shopping/lists/{lst['id']}", headers=family["mum_headers"])
    assert client.delete(f"/api/shopping/stores/{store['id']}", headers=admin_headers).status_code == 200
    # its products went with it
    assert client.delete(f"/api/shopping/products/{product['id']}", headers=family["mum_headers"]).status_code == 404


def test_store_logo(client, admin_headers, family):
    store = new_store(client, admin_headers)
    files = {"file": ("logo.png", image_bytes(600, 300, (50, 60, 70)), "image/png")}
    with_logo = client.post(f"/api/shopping/stores/{store['id']}/logo", headers=admin_headers, files=files).json()
    logo = client.get(with_logo["logo_url"], headers=family["mum_headers"])
    assert logo.status_code == 200
    from io import BytesIO

    from PIL import Image

    assert max(Image.open(BytesIO(logo.content)).size) == 256
    with SessionLocal() as db:
        assert db.get(ShoppingPhoto, with_logo["logo_id"]).unused_since is None  # a logo is in use
    removed = client.delete(f"/api/shopping/stores/{store['id']}/logo", headers=admin_headers).json()
    assert removed["logo_url"] is None
    with SessionLocal() as db:
        assert db.get(ShoppingPhoto, with_logo["logo_id"]).unused_since is not None


# --- products (REQ-BE-198) ------------------------------------------------------------------------


def test_product_crud(client, family):
    headers = family["dad_headers"]
    photo = upload(client, headers, image_bytes(80, 80, (71, 72, 73))).json()
    product = new_product(client, headers, photo_id=photo["id"])
    assert product["photo_url"] == photo["url"] and product["list_count"] == 0
    name = uniq("Hernoemd")
    changed = client.put(f"/api/shopping/products/{product['id']}", headers=headers, json={"name": name}).json()
    assert changed["name"] == name and changed["photo_id"] == photo["id"]  # photo left out: kept
    no_photo = client.put(f"/api/shopping/products/{product['id']}", headers=headers, json={"photo_id": None}).json()
    assert no_photo["photo_id"] is None
    found = client.get(f"/api/shopping/stores/ah/products?q={name.split()[-1]}", headers=headers).json()
    assert [p["id"] for p in found] == [product["id"]]
    assert client.delete(f"/api/shopping/products/{product['id']}", headers=headers).status_code == 200


def test_product_name_unique_per_store(client, family):
    name = uniq("Melk")
    new_product(client, family["mum_headers"], name=name)
    again = client.post("/api/shopping/stores/ah/products", headers=family["mum_headers"], json={"name": name.upper()})
    assert again.status_code == 400
    new_product(client, family["mum_headers"], store="jumbo", name=name)  # another store is fine
    assert (
        client.post("/api/shopping/stores/ah/products", headers=family["mum_headers"], json={"name": ""}).status_code
        == 400
    )


def test_supported_cannot_edit_products(client, family):
    headers = family["child_headers"]
    assert client.get("/api/shopping/stores/ah/products", headers=headers).status_code == 403
    assert client.post("/api/shopping/stores/ah/products", headers=headers, json={"name": uniq()}).status_code == 403
    product = new_product(client, family["mum_headers"])
    assert client.put(f"/api/shopping/products/{product['id']}", headers=headers, json={"name": "x"}).status_code == 403
    assert client.delete(f"/api/shopping/products/{product['id']}", headers=headers).status_code == 403


def test_new_item_makes_product(client, family):
    headers = family["mum_headers"]
    name = uniq("Pindakaas")
    lst = make_list(client, headers, items=[{"name": name}])
    known = make_list(client, headers, items=[{"name": name.lower()}])  # ignoring case: the same product
    assert lst["items"][0]["product_id"] == known["items"][0]["product_id"]
    assert known["items"][0]["name"] == name
    products = client.get(f"/api/shopping/stores/ah/products?q={name.split()[-1]}", headers=headers).json()
    assert len(products) == 1 and products[0]["list_count"] == 2


def test_product_change_shows_in_lists(client, family):
    headers = family["mum_headers"]
    lst = make_list(client, headers, items=[{"name": uniq("Hagel")}])
    other = make_list(client, headers, items=[{"name": lst["items"][0]["name"]}])
    photo = upload(client, headers, image_bytes(80, 80, (74, 75, 76))).json()
    name = uniq("Chocoladehagel")
    client.put(
        f"/api/shopping/products/{lst['items'][0]['product_id']}",
        headers=headers,
        json={"name": name, "photo_id": photo["id"]},
    )
    for list_id in (lst["id"], other["id"]):
        item = client.get(f"/api/shopping/lists/{list_id}", headers=headers).json()["items"][0]
        assert (item["name"], item["photo_url"]) == (name, photo["url"])


def test_item_rename_moves_to_product(client, family):
    headers = family["mum_headers"]
    old_name, new_name = uniq("Melk"), uniq("Volle melk")
    photo = upload(client, headers, image_bytes(80, 80, (77, 78, 79))).json()
    lst = make_list(client, headers, items=[{"name": old_name, "photo_id": photo["id"]}])
    other = make_list(client, headers, items=[{"name": old_name}])
    item = lst["items"][0]
    changed = client.put(
        f"/api/shopping/lists/{lst['id']}", headers=headers, json={"items": [item | {"name": new_name}]}
    ).json()
    moved = changed["items"][0]
    assert moved["id"] == item["id"] and moved["product_id"] != item["product_id"]
    assert moved["name"] == new_name
    # the old product stays, with its photo, on the other list
    kept = client.get(f"/api/shopping/lists/{other['id']}", headers=headers).json()["items"][0]
    assert (kept["name"], kept["photo_url"]) == (old_name, photo["url"])


def test_item_moved_to_existing_gives_its_photo(client, family):
    """After 'Ja' to replacing the product, the item's photo becomes the product's photo."""
    headers = family["mum_headers"]
    photo_a = upload(client, headers, image_bytes(80, 80, (80, 81, 82))).json()
    photo_b = upload(client, headers, image_bytes(80, 80, (83, 84, 85))).json()
    a, b = uniq("Appel"), uniq("Peer")
    make_list(client, headers, items=[{"name": b, "photo_id": photo_b["id"]}])
    lst = make_list(client, headers, items=[{"name": a, "photo_id": photo_a["id"]}])
    item = lst["items"][0]
    changed = client.put(f"/api/shopping/lists/{lst['id']}", headers=headers, json={"items": [item | {"name": b}]})
    assert changed.json()["items"][0]["photo_url"] == photo_a["url"]
    # without a photo, the existing product keeps its own
    c = uniq("Druif")
    make_list(client, headers, items=[{"name": c, "photo_id": photo_b["id"]}])
    added = make_list(client, headers, items=[{"name": c.lower(), "photo_id": None}])
    assert added["items"][0]["photo_url"] == photo_b["url"]


def test_item_photo_changes_product(client, family):
    headers = family["mum_headers"]
    lst = make_list(client, headers, items=[{"name": uniq("Rijst")}])
    other = make_list(client, headers, items=[{"name": lst["items"][0]["name"]}])
    photo = upload(client, headers, image_bytes(80, 80, (86, 87, 88))).json()
    item = lst["items"][0]
    client.put(f"/api/shopping/lists/{lst['id']}", headers=headers, json={"items": [item | {"photo_id": photo["id"]}]})
    assert (
        client.get(f"/api/shopping/lists/{other['id']}", headers=headers).json()["items"][0]["photo_id"] == photo["id"]
    )
    # a new item without a photo never removes the product's photo
    make_list(client, headers, items=[{"name": item["name"], "photo_id": None}])
    assert (
        client.get(f"/api/shopping/lists/{other['id']}", headers=headers).json()["items"][0]["photo_id"] == photo["id"]
    )


def test_older_app_without_photo_keeps_product_photo(client, family):
    """An app that leaves photo_id out of an item does not change the product's photo."""
    headers = family["mum_headers"]
    photo = upload(client, headers, image_bytes(80, 80, (89, 90, 91))).json()
    lst = make_list(client, headers, items=[{"name": uniq("Koffie"), "photo_id": photo["id"]}])
    item = lst["items"][0]
    changed = client.put(
        f"/api/shopping/lists/{lst['id']}",
        headers=headers,
        json={"items": [{"id": item["id"], "name": item["name"], "quantity": 3}]},
    ).json()
    assert changed["items"][0]["photo_id"] == photo["id"] and changed["items"][0]["quantity"] == 3


def test_product_once_per_list(client, family):
    headers = family["mum_headers"]
    name = uniq("Ei")
    response = client.post(
        "/api/shopping/lists",
        headers=headers,
        json={"name": uniq(), "store": "ah", "items": [{"name": name, "quantity": 2}, {"name": name.lower()}]},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == f"{name} staat al op deze lijst"
    lst = make_list(client, headers, items=[{"name": name}])
    response = client.put(
        f"/api/shopping/lists/{lst['id']}", headers=headers, json={"items": lst["items"] + [{"name": name.upper()}]}
    )
    assert response.status_code == 400
    assert len(client.get(f"/api/shopping/lists/{lst['id']}", headers=headers).json()["items"]) == 1


def test_product_on_list_not_deleted(client, family):
    headers = family["mum_headers"]
    lst = make_list(client, headers, items=[{"name": uniq("Suiker")}])
    product_id = lst["items"][0]["product_id"]
    response = client.delete(f"/api/shopping/products/{product_id}", headers=headers)
    assert response.status_code == 400
    assert response.json()["detail"] == "Dit product staat nog op een boodschappenlijst"
    client.delete(f"/api/shopping/lists/{lst['id']}", headers=headers)
    assert client.delete(f"/api/shopping/products/{product_id}", headers=headers).status_code == 200


def test_deleted_product_photo_unused(client, family):
    headers = family["mum_headers"]
    photo = upload(client, headers, image_bytes(80, 80, (92, 93, 94))).json()
    product = new_product(client, headers, photo_id=photo["id"])
    with SessionLocal() as db:
        assert db.get(ShoppingPhoto, photo["id"]).unused_since is None
    client.delete(f"/api/shopping/products/{product['id']}", headers=headers)
    with SessionLocal() as db:
        assert db.get(ShoppingPhoto, photo["id"]).unused_since is not None


def _migration():
    path = Path(__file__).parent.parent / "alembic" / "versions" / "020_shopping_stores_products.py"
    spec = importlib.util.spec_from_file_location("migration_020", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_product_migration():
    """The backfill on its own database: items become products by name, with the latest photo."""
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        for sql in (
            "CREATE TABLE shopping_photos (id INTEGER PRIMARY KEY, unused_since DATETIME)",
            "CREATE TABLE shopping_stores (id TEXT PRIMARY KEY, name TEXT, search_url TEXT,"
            " logo_photo_id INTEGER, position INTEGER, created_at DATETIME)",
            "CREATE TABLE shopping_lists (id INTEGER PRIMARY KEY, store TEXT)",
            "CREATE TABLE shopping_products (id INTEGER PRIMARY KEY AUTOINCREMENT, store TEXT, name TEXT,"
            " name_key TEXT, photo_id INTEGER, updated_at DATETIME)",
            "CREATE TABLE shopping_items (id INTEGER PRIMARY KEY, list_id INTEGER, name TEXT, photo_id INTEGER,"
            " product_id INTEGER, updated_at DATETIME)",
            "INSERT INTO shopping_photos VALUES (1, NULL), (2, NULL), (3, NULL)",
            "INSERT INTO shopping_lists VALUES (10, 'ah'), (11, 'ah'), (12, 'jumbo')",
            # Melk twice at AH: the newest item with a photo wins; Brood has no photo; photo 3 is unused
            "INSERT INTO shopping_items VALUES (1, 10, 'Melk', 1, NULL, '2026-01-01'),"
            " (2, 11, 'melk', 2, NULL, '2026-02-01'), (3, 11, 'Brood', NULL, NULL, '2026-03-01'),"
            " (4, 12, 'Melk', NULL, NULL, '2026-01-01')",
        ):
            conn.execute(sa.text(sql))
        module = _migration()
        module.seed_stores(conn)
        module.seed_stores(conn)  # twice: no duplicates
        module.backfill_products(conn)
        stores = [r[0] for r in conn.execute(sa.text("SELECT id FROM shopping_stores ORDER BY position"))]
        products = conn.execute(sa.text("SELECT id, store, name, photo_id FROM shopping_products")).fetchall()
        items = dict(conn.execute(sa.text("SELECT id, product_id FROM shopping_items")).fetchall())
        photos = dict(conn.execute(sa.text("SELECT id, unused_since IS NULL FROM shopping_photos")).fetchall())
    assert stores == ["ah", "jumbo", "vomar", "aldi", "other"]
    by_key = {(store, name.lower()): (pid, photo) for pid, store, name, photo in products}
    assert len(products) == 3
    melk, melk_photo = by_key[("ah", "melk")]
    assert melk_photo == 2 and items[1] == items[2] == melk
    assert by_key[("ah", "brood")][1] is None and by_key[("jumbo", "melk")][0] == items[4]
    assert photos == {1: False, 2: True, 3: False}


# --- website (REQ-BE-197, REQ-BE-199) -------------------------------------------------------------


def test_stores_page(client, family):
    browser = browser_for(family["dad"])
    page = browser.get("/boodschappen/winkels")
    assert page.status_code == 200
    for text in ("Boodschappenlijsten", "Winkels", 'href="/boodschappen"', 'href="/boodschappen/winkels"'):
        assert text in page.text
    lists = browser.get("/boodschappen").text
    assert 'href="/boodschappen/winkels"' in lists  # the same menu on the left
    script = browser.get(page.text.split('src="')[-1].split('"')[0])
    for endpoint in ("/api/shopping/stores", "/products", "/logo", "/api/shopping/photos"):
        assert endpoint in script.text


def test_stores_page_refuses_supported(client, family):
    browser = browser_for(family["child"])
    response = browser.get("/boodschappen/winkels")
    assert response.status_code == 303 and response.headers["location"] == "/dashboard"
