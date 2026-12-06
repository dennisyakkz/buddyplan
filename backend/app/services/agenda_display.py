"""Display text helpers for agenda items (feed prefix, times, hide title)."""

from datetime import date

from app.models import AgendaItem, PersonCalendarFeed
from app.services.color_palette import label_to_badge_classes
from app.services.recurrence import times_on_date
from app.services.voetbal_feed import feed_item_title


def build_agenda_display_text(
    item: AgendaItem,
    feed: PersonCalendarFeed | None,
    *,
    prefix: str | None = None,
    target: date | None = None,
) -> str:
    """Build the user-facing label for an agenda item, on target when it spans several dates."""
    prefix_value = prefix if prefix is not None else ((feed.prefix or "").strip() if feed else "")
    # Manual/app items always show times; feed items honor feed.show_times
    source = (getattr(item, "source", None) or "manual").lower()
    is_manual = source == "manual"
    show_times = bool(feed and feed.show_times) or is_manual
    hide_title = bool(feed and feed.hide_title and show_times)

    start_time, end_time = item_times(item, target)
    time_str = ""
    if show_times and (start_time or end_time):
        if start_time and end_time:
            time_str = f"{start_time}-{end_time}"
        elif start_time:
            time_str = start_time
        else:
            time_str = f"tot {end_time}"  # REQ-BE-111: the last date of a multi-day item

    title = feed_item_title(item, feed)
    if hide_title and time_str:
        content = time_str
    elif time_str:
        content = f"{time_str} {title}"
    else:
        content = title

    return f"{prefix_value}: {content}" if prefix_value else content


def shown_title(item: AgendaItem, feed: PersonCalendarFeed | None, *, prefix: str | None = None) -> str:
    """The title every view shows (REQ-BE-112): the feed's title after the voetbal.nl rules, with the
    feed's prefix in front. With 'Omschrijving verbergen' the feed's title is left out: the prefix alone,
    else the feed's label, else 'Afspraak'. Applied when answering, so a changed rule shows without a
    new import."""
    prefix_value = prefix if prefix is not None else ((feed.prefix or "").strip() if feed else "")
    if feed and feed.hide_title:
        return prefix_value or (feed.label or "").strip() or "Afspraak"
    title = feed_item_title(item, feed)
    return f"{prefix_value}: {title}" if prefix_value else title


def build_agenda_event_dict(
    item: AgendaItem,
    feed: PersonCalendarFeed | None,
    *,
    prefix: str | None = None,
    color: str | None = None,
    color_label: str | None = None,
    target: date | None = None,
) -> dict:
    """Structured calendar event; times are always included when present on the item (on target)."""
    prefix_value = prefix if prefix is not None else ((feed.prefix or "").strip() if feed else "")
    start_time, end_time = item_times(item, target)
    return {
        "text": build_agenda_display_text(item, feed, prefix=prefix_value, target=target),
        "color": color,
        "color_label": color_label,
        "badge_classes": label_to_badge_classes(color_label),
        "title": shown_title(item, feed, prefix=prefix_value),
        "start_time": start_time,
        "end_time": end_time,
    }


def item_times(item: AgendaItem, target: date | None) -> tuple[str | None, str | None]:
    """The item's start and end time on target; its own times without a target."""
    if target is None:
        return item.start_time, item.end_time
    return times_on_date(item.start_time, item.end_time, item.anchor_date, item.last_date, target)


def agenda_event_sort_key(event: dict) -> tuple:
    start = event.get("start_time")
    return (start is None, start or "99:99", event.get("title") or "")


def feed_for_item(
    item: AgendaItem,
    feeds: dict[int, PersonCalendarFeed],
) -> PersonCalendarFeed | None:
    if not item.feed_id:
        return None
    return feeds.get(item.feed_id)
