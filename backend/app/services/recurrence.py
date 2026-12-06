from datetime import date, datetime, timedelta

DUTCH_DAYS = ["Maandag", "Dinsdag", "Woensdag", "Donderdag", "Vrijdag", "Zaterdag", "Zondag"]
DUTCH_MONTHS = [
    "",
    "Januari",
    "Februari",
    "Maart",
    "April",
    "Mei",
    "Juni",
    "Juli",
    "Augustus",
    "September",
    "Oktober",
    "November",
    "December",
]
DAY_KEYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def monday_of_week(d: date) -> date:
    return d.fromordinal(d.toordinal() - d.weekday())


def week_dates(reference: date | None = None) -> list[date]:
    ref = reference or date.today()
    start = monday_of_week(ref)
    return [start.fromordinal(start.toordinal() + i) for i in range(7)]


def format_dutch_date(d: date) -> str:
    return f"{d.day} {DUTCH_MONTHS[d.month]}"


def format_dutch_day(d: date) -> str:
    return DUTCH_DAYS[d.weekday()]


def occurs_on_date(
    repeat_type: str,
    repeat_weekdays: list[int],
    anchor_date: date | None,
    end_date: date | None,
    target: date,
    last_date: date | None = None,
) -> bool:
    """Whether an item occurs on target. last_date makes a non-repeating item span several dates
    (REQ-BE-110)."""
    if not anchor_date:
        return False

    if repeat_type == "once" and last_date and last_date > anchor_date:
        return anchor_date <= target <= last_date

    if repeat_type != "once" and target < anchor_date:
        return False

    if end_date and target > end_date:
        return False

    weekday = target.weekday()

    if repeat_type == "once":
        return target == anchor_date

    if repeat_type == "daily":
        return True

    if repeat_type == "weekly":
        return weekday == anchor_date.weekday()

    if repeat_type == "biweekly":
        days_diff = (target - anchor_date).days
        return days_diff >= 0 and days_diff % 14 == 0 and weekday == anchor_date.weekday()

    if repeat_type == "weekdays":
        return weekday in repeat_weekdays

    return False


def times_on_date(
    start_time: str | None,
    end_time: str | None,
    anchor_date: date | None,
    last_date: date | None,
    target: date,
) -> tuple[str | None, str | None]:
    """The start and end time an item shows on target (REQ-BE-111). An item spanning several dates
    shows its start time on the first, nothing in between and its end time on the last."""
    if not anchor_date or not last_date or last_date <= anchor_date:
        return start_time, end_time
    if target == anchor_date:
        return start_time, None
    if target == last_date:
        return None, end_time
    return None, None


def span_last_date(start: date | datetime, end: date | datetime | None) -> date | None:
    """The last date of an imported event that spans several dates (REQ-BE-110), or None when it
    stays on its start date. Timed values must be in local time. An all-day event's end date is
    exclusive; a timed event spans only when it lasts 24 hours or more, and an end at 00:00 belongs
    to the day before."""
    if end is None:
        return None
    start_timed, end_timed = isinstance(start, datetime), isinstance(end, datetime)
    if not start_timed and not end_timed:
        last = end - timedelta(days=1)
        return last if last > start else None
    if not (start_timed and end_timed):
        return None
    try:
        if end - start < timedelta(hours=24):
            return None
    except TypeError:  # one aware, one floating
        return None
    last = end.date()
    if end.hour == 0 and end.minute == 0:
        last -= timedelta(days=1)
    return last if last > start.date() else None
