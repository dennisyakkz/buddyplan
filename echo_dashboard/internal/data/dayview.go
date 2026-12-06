package data

import (
	"sort"
	"strconv"
	"strings"
	"time"
)

var (
	dutchDays   = [...]string{"Zondag", "Maandag", "Dinsdag", "Woensdag", "Donderdag", "Vrijdag", "Zaterdag"}
	dutchMonths = [...]string{"januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus",
		"september", "oktober", "november", "december"}
)

// DayTitle is the day view's title, as "Maandag 3 december"; the server's day and date when the ISO
// date is missing or wrong (REQ-DSH-023).
func DayTitle(d WeekDay) string {
	t, err := time.Parse(isoLayout, strings.TrimSpace(d.ISO))
	if err != nil {
		return d.Day + " " + d.Date
	}
	return dutchDays[t.Weekday()] + " " + strconv.Itoa(t.Day()) + " " + dutchMonths[t.Month()-1]
}

// DayEvent is one row of the day view.
type DayEvent struct {
	Person string
	Item   CalendarItem
}

// DayEvents gives the items of day 0 (Monday) .. 6 of every person, or of person only when it is not
// "": those without a time first, then by start time, then by title (REQ-DSH-023).
func DayEvents(people []PersonCalendar, day int, person string) []DayEvent {
	var out []DayEvent
	for _, p := range people {
		if person != "" && p.Name != person {
			continue
		}
		for _, it := range p.EventsForDay(day) {
			out = append(out, DayEvent{Person: p.Name, Item: it})
		}
	}
	sort.SliceStable(out, func(i, j int) bool {
		a, b := out[i].Item, out[j].Item
		if DayViewLess(a, b) || DayViewLess(b, a) {
			return DayViewLess(a, b)
		}
		return strings.ToLower(a.DisplayTitle()) < strings.ToLower(b.DisplayTitle())
	})
	return out
}
