package data

import (
	"sort"
	"time"
)

// Week windows, as in dashboard_app's WeekDates.
const (
	InitialWeeksBefore = 1
	InitialWeeksAfter  = 6
	PrefetchThreshold  = 2
	PrefetchChunkWeeks = 3

	// MaxRequestWeeks is the most weeks one GET /api/dashboard may cover (83 days, REQ-BE-002).
	MaxRequestWeeks = 12

	// Cached weeks further than this from today and from the viewed week are dropped (REQ-DSH-004).
	KeepWeeksAroundToday = 8
	KeepWeeksAroundView  = 4
)

const isoLayout = "2006-01-02"

// Dates are civil dates in ISO form ("2026-11-02"). They are computed in UTC, where every day has 24
// hours, so a DST change can't shift them; only "today" depends on the time zone.

func parse(iso string) time.Time {
	t, err := time.Parse(isoLayout, iso)
	if err != nil {
		panic("data: not an ISO date: " + iso)
	}
	return t
}

// Today is the ISO date of now in now's own location.
func Today(now time.Time) string { return now.Format(isoLayout) }

// MondayOf is the Monday of the week isoDate falls in; Sunday belongs to the week before.
func MondayOf(isoDate string) string {
	t := parse(isoDate)
	back := (int(t.Weekday()) + 6) % 7
	return t.AddDate(0, 0, -back).Format(isoLayout)
}

// AddDays moves isoDate by days.
func AddDays(isoDate string, days int) string {
	return parse(isoDate).AddDate(0, 0, days).Format(isoLayout)
}

// AddWeeks moves a Monday by weeks.
func AddWeeks(monday string, weeks int) string { return AddDays(monday, 7*weeks) }

// WeeksBetween is the absolute number of whole weeks between two Mondays.
func WeeksBetween(a, b string) int {
	d := parse(b).Sub(parse(a))
	if d < 0 {
		d = -d
	}
	return int(d / (7 * 24 * time.Hour))
}

// DefaultWindow is one week before anchor to six after.
func DefaultWindow(anchorMonday string) []string {
	var weeks []string
	for i := -InitialWeeksBefore; i <= InitialWeeksAfter; i++ {
		weeks = append(weeks, AddWeeks(anchorMonday, i))
	}
	return weeks
}

// ChunkWeekStarts splits Mondays into sorted groups that each fit in one dashboard request.
func ChunkWeekStarts(weekStarts []string, maxWeeks int) [][]string {
	var chunks [][]string
	for _, w := range sortedUnique(weekStarts) {
		if n := len(chunks); n > 0 && WeeksBetween(chunks[n-1][0], w) < maxWeeks {
			chunks[n-1] = append(chunks[n-1], w)
		} else {
			chunks = append(chunks, []string{w})
		}
	}
	return chunks
}

// ShouldKeepWeek says whether a cached week is still worth keeping and refreshing.
func ShouldKeepWeek(weekStart, todayMonday, viewMonday string) bool {
	return WeeksBetween(weekStart, todayMonday) <= KeepWeeksAroundToday ||
		WeeksBetween(weekStart, viewMonday) <= KeepWeeksAroundView
}

// DateRange runs from the first Monday to the Sunday after the last one.
func DateRange(weekStarts []string) (start, end string) {
	s := sortedUnique(weekStarts)
	return s[0], AddDays(s[len(s)-1], 6)
}

func sortedUnique(in []string) []string {
	seen := map[string]bool{}
	var out []string
	for _, s := range in {
		if !seen[s] {
			seen[s] = true
			out = append(out, s)
		}
	}
	sort.Strings(out)
	return out
}
