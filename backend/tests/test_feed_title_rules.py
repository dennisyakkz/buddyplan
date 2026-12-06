"""REQ-BE-112: the feed's title rules in every view; REQ-BE-043: imported items are read-only."""

from datetime import date

from app.database import SessionLocal
from app.models import AgendaItem, PersonCalendarFeed, PersonGoogleAuth, PersonGoogleCalendarFeed

DAY = date(2026, 12, 19)  # a Saturday
MONDAY, SUNDAY = date(2026, 12, 14), date(2026, 12, 20)
URL = "https://example.test/feed.ics"


def add_feed_item(person_id: int, title: str, **feed_fields) -> tuple[int, int]:
    """A feed of person_id with one imported item on DAY; returns (feed id, item id)."""
    db = SessionLocal()
    try:
        feed = PersonCalendarFeed(person_id=person_id, url=URL, label="F", **feed_fields)
        db.add(feed)
        db.flush()
        item = AgendaItem(
            person_id=person_id,
            title=title,
            source="ical",
            feed_id=feed.id,
            repeat_type="once",
            anchor_date=DAY,
            start_time="10:30",
            end_time="11:30",
        )
        db.add(item)
        db.commit()
        return feed.id, item.id
    finally:
        db.close()


def views(client, headers, person, item_id) -> dict:
    """The title of the item in every endpoint, and the dashboard's week calendar text."""
    dash = client.get(f"/api/dashboard?start_date={MONDAY}&end_date={SUNDAY}", headers=headers).json()
    [row] = [r for r in dash["weeks"][0]["calendar"] if r["name"] == person["name"]]
    [event] = row["saturday"]
    listed = client.get(f"/api/mobile/calendar?start={DAY}&end={DAY}", headers=headers).json()
    [mobile] = [e for e in listed if e["id"] == item_id]
    agenda = client.get(f"/api/agenda?person_id={person['id']}&date={DAY}", headers=headers).json()
    [web] = [i for i in agenda if i["id"] == item_id]
    return {
        "dashboard": event["title"],
        "mobile list": mobile["title"],
        "mobile item": client.get(f"/api/mobile/calendar/{item_id}", headers=headers).json()["title"],
        "web agenda": web["title"],
        "text": event["text"],
    }


def titles(found: dict) -> set[str]:
    return {v for k, v in found.items() if k != "text"}


def test_prefix_in_every_view(client, admin_headers, make_user):
    person, _ = make_user("Werk")
    _feed, item = add_feed_item(person["id"], "Overleg", prefix="Werk", show_times=True)
    found = views(client, admin_headers, person, item)
    assert titles(found) == {"Werk: Overleg"}
    assert found["text"] == "10:30-11:30 Werk: Overleg"


def test_voetbal_rules_with_prefix(client, admin_headers, make_user):
    person, _ = make_user("Voetbal")
    _feed, item = add_feed_item(
        person["id"],
        "FC Club JO15-1 - SV Other JO15-2",
        prefix="JO15",
        is_voetbal=True,
        home_away_mode=True,
        own_team="FC Club JO15-1",
    )
    assert titles(views(client, admin_headers, person, item)) == {"JO15: Voetbal thuis tegen SV Other JO15-2"}


def test_hide_title_in_every_view(client, admin_headers, make_user):
    person, _ = make_user("Dienst")
    _feed, item = add_feed_item(person["id"], "productief", prefix="Werk", show_times=True, hide_title=True)
    found = views(client, admin_headers, person, item)
    assert found["text"] == "10:30-11:30 Werk"
    assert titles(found) == {"Werk"}

    # 'Omschrijving verbergen' without 'Tijden tonen': the prefix alone, everywhere.
    person, _ = make_user("Zonder tijden")
    _feed, item = add_feed_item(person["id"], "productief", prefix="Werk", hide_title=True)
    found = views(client, admin_headers, person, item)
    assert found["text"] == "Werk"
    assert titles(found) == {"Werk"}

    person, _ = make_user("Label")
    _feed, item = add_feed_item(person["id"], "productief", show_times=True, hide_title=True)  # label "F"
    assert titles(views(client, admin_headers, person, item)) == {"F"}

    person, _ = make_user("Leeg")
    _feed, item = add_feed_item(person["id"], "productief", show_times=True, hide_title=True)
    db = SessionLocal()
    try:
        db.get(PersonCalendarFeed, _feed).label = ""
        db.commit()
    finally:
        db.close()
    assert titles(views(client, admin_headers, person, item)) == {"Afspraak"}


def test_new_version_changes_the_etag(client, admin_headers, monkeypatch):
    monkeypatch.setenv("BUDDYPLAN_BUILD_VERSION", "0.9.0")
    before = client.get("/api/dashboard/etag", headers=admin_headers).json()["etag"]
    monkeypatch.setenv("BUDDYPLAN_BUILD_VERSION", "0.9.1")
    assert client.get("/api/dashboard/etag", headers=admin_headers).json()["etag"] != before


def test_changed_prefix_shows_at_once(client, admin_headers, make_user):
    person, headers = make_user("Wijzig")
    feed_id, item = add_feed_item(person["id"], "Overleg", prefix="Werk")
    etag = client.get("/api/dashboard/etag", headers=admin_headers).json()["etag"]

    response = client.put(
        f"/api/me/feeds/{feed_id}", headers=headers, json={"url": URL, "label": "F", "prefix": "Kantoor"}
    )
    assert response.status_code == 200, response.text

    assert client.get("/api/dashboard/etag", headers=admin_headers).json()["etag"] != etag
    assert titles(views(client, admin_headers, person, item)) == {"Kantoor: Overleg"}
    db = SessionLocal()
    try:
        assert db.get(AgendaItem, item).title == "Overleg"  # the stored title is the feed's
    finally:
        db.close()


def test_imported_items_are_read_only(client, make_user):
    person, headers = make_user("Alleen lezen")
    _feed, ical_item = add_feed_item(person["id"], "Overleg")
    db = SessionLocal()
    try:
        auth = PersonGoogleAuth(person_id=person["id"])
        db.add(auth)
        db.flush()
        gfeed = PersonGoogleCalendarFeed(person_id=person["id"], auth_id=auth.id, google_calendar_id="primary")
        db.add(gfeed)
        db.flush()
        gitem = AgendaItem(
            person_id=person["id"], title="Google", source="gcal", google_feed_id=gfeed.id, anchor_date=DAY
        )
        db.add(gitem)
        db.commit()
        gcal_item = gitem.id
    finally:
        db.close()

    for item_id, title in ((ical_item, "Overleg"), (gcal_item, "Google")):
        changed = client.put(f"/api/agenda/{item_id}", headers=headers, json={"title": "Anders"})
        assert changed.status_code == 403
        assert changed.json()["detail"] == "Agenda-items uit een feed kunnen niet worden bewerkt"
        deleted = client.delete(f"/api/agenda/{item_id}", headers=headers)
        assert deleted.status_code == 403
        assert deleted.json()["detail"] == "Agenda-items uit een feed kunnen niet worden verwijderd"
        db = SessionLocal()
        try:
            assert db.get(AgendaItem, item_id).title == title
        finally:
            db.close()

    manual = client.post(
        "/api/agenda",
        headers=headers,
        json={"person_id": person["id"], "title": "Zelf", "anchor_date": DAY.isoformat()},
    )
    assert manual.status_code == 200, manual.text
    changed = client.put(f"/api/agenda/{manual.json()['id']}", headers=headers, json={"title": "Zelf gewijzigd"})
    assert changed.status_code == 200
    assert changed.json()["title"] == "Zelf gewijzigd"
