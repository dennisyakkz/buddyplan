"""REQ-BE-110 / REQ-BE-111: imported items of more than one day occur on every date they cover."""

from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

from alembic.config import Config
from icalendar import Calendar

from alembic import command
from app.database import SessionLocal
from app.models import AgendaItem, PersonCalendarFeed, PersonGoogleAuth, PersonGoogleCalendarFeed
from app.services.agenda_display import build_agenda_display_text
from app.services.google_sync_service import _parse_moment
from app.services.ical_sync_service import _items_from_calendar
from app.services.recurrence import occurs_on_date, span_last_date

ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"
FEED = SimpleNamespace(id=1, person_id=7)
FRIDAY = date(2026, 12, 18)


def parse(*event_lines: str):
    body = "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "BEGIN:VEVENT", *event_lines, "END:VEVENT", "END:VCALENDAR"])
    [item] = _items_from_calendar(FEED, Calendar.from_ical(body.encode()))
    return item


def dates_of(item, start=date(2026, 12, 14), days=21) -> list[date]:
    candidates = (start + timedelta(days=n) for n in range(days))
    return [
        d
        for d in candidates
        if occurs_on_date(item.repeat_type, item.get_weekdays(), item.anchor_date, item.end_date, d, item.last_date)
    ]


def days(first: date, count: int) -> list[date]:
    return [first + timedelta(days=n) for n in range(count)]


def test_ical_all_day_span():
    holiday = parse("UID:a", "SUMMARY:Vakantie", "DTSTART;VALUE=DATE:20261221", "DTEND;VALUE=DATE:20261226")
    assert holiday.last_date == date(2026, 12, 25)  # the end date is exclusive
    assert dates_of(holiday) == days(date(2026, 12, 21), 5)

    one_day = parse("UID:b", "SUMMARY:Studiedag", "DTSTART;VALUE=DATE:20261221", "DTEND;VALUE=DATE:20261222")
    assert one_day.last_date is None
    assert dates_of(one_day) == [date(2026, 12, 21)]

    by_duration = parse("UID:c", "SUMMARY:Kamp", "DTSTART;VALUE=DATE:20261221", "DURATION:P3D")
    assert dates_of(by_duration) == days(date(2026, 12, 21), 3)


def test_ical_timed_span():
    # Friday 19:00 to Sunday 16:00 local time (UTC+1 in December)
    weekend = parse("UID:d", "SUMMARY:Weekend weg", "DTSTART:20261218T180000Z", "DTEND:20261220T150000Z")
    assert (weekend.start_time, weekend.end_time) == ("19:00", "16:00")
    assert dates_of(weekend) == days(FRIDAY, 3)

    # ending at 00:00 on Sunday: Sunday is not part of it
    to_midnight = parse("UID:e", "SUMMARY:Weekend weg", "DTSTART:20261218T180000Z", "DTEND:20261219T230000Z")
    assert dates_of(to_midnight) == days(FRIDAY, 2)


def test_short_items_stay_on_start_date():
    past_midnight = parse("UID:f", "SUMMARY:Feest", "DTSTART:20261218T210000Z", "DTEND:20261219T000000Z")
    assert (past_midnight.start_time, past_midnight.end_time) == ("22:00", "01:00")
    assert past_midnight.last_date is None
    assert dates_of(past_midnight) == [FRIDAY]

    almost_a_day = parse("UID:g", "SUMMARY:Dienst", "DTSTART:20261218T190000Z", "DTEND:20261219T170000Z")
    assert almost_a_day.last_date is None  # 22 hours
    assert dates_of(almost_a_day) == [FRIDAY]


def test_repeating_items_do_not_span():
    weekly = parse(
        "UID:h",
        "SUMMARY:Logeren",
        "DTSTART;VALUE=DATE:20261218",
        "DTEND;VALUE=DATE:20261220",
        "RRULE:FREQ=WEEKLY",
    )
    assert weekly.last_date is None
    assert dates_of(weekly) == [FRIDAY, FRIDAY + timedelta(days=7), FRIDAY + timedelta(days=14)]


def test_google_spans():
    def last(start: dict, end: dict):
        return span_last_date(_parse_moment(start), _parse_moment(end))

    assert last({"date": "2026-12-21"}, {"date": "2026-12-26"}) == date(2026, 12, 25)
    assert last({"date": "2026-12-21"}, {"date": "2026-12-22"}) is None  # one all-day date
    assert last({"dateTime": "2026-12-18T19:00:00+01:00"}, {"dateTime": "2026-12-20T16:00:00+01:00"}) == date(
        2026, 12, 20
    )
    assert last({"dateTime": "2026-12-18T19:00:00+01:00"}, {"dateTime": "2026-12-20T00:00:00+01:00"}) == date(
        2026, 12, 19
    )
    assert last({"dateTime": "2026-12-18T22:00:00+01:00"}, {"dateTime": "2026-12-19T01:00:00+01:00"}) is None
    # given in another zone, read in local time
    assert last({"dateTime": "2026-12-18T18:00:00Z"}, {"dateTime": "2026-12-20T15:00:00Z"}) == date(2026, 12, 20)


def test_google_feeds_resync_once(make_user):
    person, _headers = make_user("Google")
    db = SessionLocal()
    try:
        auth = PersonGoogleAuth(person_id=person["id"])
        db.add(auth)
        db.flush()
        feed = PersonGoogleCalendarFeed(
            person_id=person["id"], auth_id=auth.id, google_calendar_id="primary", sync_token="token-1"
        )
        db.add(feed)
        db.commit()
        feed_id = feed.id
    finally:
        db.close()

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "011_echo_upgrades")
    command.upgrade(cfg, "head")

    db = SessionLocal()
    try:
        assert db.get(PersonGoogleCalendarFeed, feed_id).sync_token is None
    finally:
        db.close()


def weekend_item(**fields):
    values = {
        "title": "Weekend weg",
        "source": "ical",
        "start_time": "19:00",
        "end_time": "16:00",
        "anchor_date": FRIDAY,
        "last_date": FRIDAY + timedelta(days=2),
    }
    return SimpleNamespace(**{**values, **fields})


def test_display_text_until_end():
    feed = SimpleNamespace(prefix="", show_times=True, hide_title=False, is_voetbal=False)
    texts = [build_agenda_display_text(weekend_item(), feed, target=d) for d in days(FRIDAY, 3)]
    assert texts == ["19:00 Weekend weg", "Weekend weg", "tot 16:00 Weekend weg"]
    # without a date, the item's own times
    assert build_agenda_display_text(weekend_item(), feed) == "19:00-16:00 Weekend weg"
    # a manual item with only an end time
    manual = weekend_item(source="manual", start_time=None, last_date=None)
    assert build_agenda_display_text(manual, None, target=FRIDAY) == "tot 16:00 Weekend weg"


def test_display_text_without_times():
    hidden = SimpleNamespace(prefix="", show_times=False, hide_title=False, is_voetbal=False)
    texts = [build_agenda_display_text(weekend_item(), hidden, target=d) for d in days(FRIDAY, 3)]
    assert texts == ["Weekend weg"] * 3


def test_api_times_per_date(client, admin_headers, make_user):
    person, _headers = make_user("Weekend")
    monday = FRIDAY - timedelta(days=FRIDAY.weekday())
    db = SessionLocal()
    try:
        feed = PersonCalendarFeed(person_id=person["id"], url="https://example.test/w.ics", label="W", show_times=True)
        db.add(feed)
        db.flush()
        db.add(
            AgendaItem(
                person_id=person["id"],
                title="Weekend weg",
                source="ical",
                feed_id=feed.id,
                repeat_type="once",
                anchor_date=FRIDAY,
                last_date=FRIDAY + timedelta(days=2),
                start_time="19:00",
                end_time="16:00",
            )
        )
        db.add(
            AgendaItem(
                person_id=person["id"],
                title="Vakantie",
                source="ical",
                feed_id=feed.id,
                repeat_type="once",
                anchor_date=monday,
                last_date=monday + timedelta(days=1),
            )
        )
        db.commit()
    finally:
        db.close()

    sunday = FRIDAY + timedelta(days=2)
    calendar = client.get(f"/api/mobile/calendar?start={monday}&end={sunday}", headers=admin_headers).json()
    mine = [(e["date"], e["title"], e["start_time"], e["end_time"]) for e in calendar if e["person_id"] == person["id"]]
    assert sorted(mine) == [
        ("2026-12-14", "Vakantie", None, None),
        ("2026-12-15", "Vakantie", None, None),
        ("2026-12-18", "Weekend weg", "19:00", None),
        ("2026-12-19", "Weekend weg", None, None),
        ("2026-12-20", "Weekend weg", None, "16:00"),
    ]

    dashboard = client.get(f"/api/dashboard?start_date={monday}&end_date={sunday}", headers=admin_headers).json()
    [week] = dashboard["weeks"]
    [row] = [r for r in week["calendar"] if r["name"] == person["name"]]
    assert [(e["text"], e["start_time"], e["end_time"]) for e in row["friday"]] == [
        ("19:00 Weekend weg", "19:00", None)
    ]
    assert [(e["text"], e["start_time"], e["end_time"]) for e in row["saturday"]] == [("Weekend weg", None, None)]
    assert [(e["text"], e["start_time"], e["end_time"]) for e in row["sunday"]] == [
        ("tot 16:00 Weekend weg", None, "16:00")
    ]
    assert [e["text"] for e in row["tuesday"]] == ["Vakantie"]
