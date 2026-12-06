package data

import (
	"math/rand/v2"
	"slices"
	"testing"
	"time"
)

// Ported from dashboard_app's ModelsTest, WeekDatesTest, DayTrackerTest and TaskApprovalTest.

func eq[T comparable](t *testing.T, got, want T) {
	t.Helper()
	if got != want {
		t.Errorf("got %v, want %v", got, want)
	}
}

func TestDisplayTitlePrefersTitleOverText(t *testing.T) {
	eq(t, CalendarItem{Text: "16:00 Zwemles", Title: "Zwemles"}.DisplayTitle(), "Zwemles")
	eq(t, CalendarItem{Text: " School: Studiedag ", Title: " "}.DisplayTitle(), "School: Studiedag")
}

func TestDigitalTimeSuffix(t *testing.T) {
	eq(t, CalendarItem{StartTime: "16:00", EndTime: "17:00"}.DigitalTimeSuffix(), "(16:00-17:00)")
	eq(t, CalendarItem{StartTime: "16:00"}.DigitalTimeSuffix(), "(16:00)")
	eq(t, CalendarItem{EndTime: "17:00"}.DigitalTimeSuffix(), "(tot 17:00)")
	eq(t, CalendarItem{}.DigitalTimeSuffix(), "")
}

func TestHasStartTimeOnlyAcceptsValidClockTimes(t *testing.T) {
	for in, want := range map[string]bool{"09:30": true, " 0:00 ": true, "24:00": false, "9.30": false, "aa:bb": false, "": false} {
		eq(t, CalendarItem{StartTime: in}.HasStartTime(), want)
	}
}

func TestDayViewSortsAllDayItemsFirstThenByTime(t *testing.T) {
	items := []CalendarItem{{Title: "Tandarts", StartTime: "14:00"}, {Title: "Studiedag"}, {Title: "Zwemles", StartTime: "09:00"}}
	slices.SortStableFunc(items, func(a, b CalendarItem) int {
		switch {
		case DayViewLess(a, b):
			return -1
		case DayViewLess(b, a):
			return 1
		}
		return 0
	})
	var got []string
	for _, i := range items {
		got = append(got, i.DisplayTitle())
	}
	if !slices.Equal(got, []string{"Studiedag", "Zwemles", "Tandarts"}) {
		t.Errorf("got %v", got)
	}
}

func TestEventsForDayMapsIndexToWeekday(t *testing.T) {
	wed := []CalendarItem{{Title: "Muziekles"}}
	p := PersonCalendar{Name: "Kind", Wednesday: wed}
	eq(t, len(p.EventsForDay(2)), 1)
	eq(t, len(p.EventsForDay(0)), 0)
	eq(t, len(p.EventsForDay(7)), 0)
}

func TestMondayOf(t *testing.T) {
	eq(t, MondayOf("2026-11-02"), "2026-11-02")
	eq(t, MondayOf("2026-11-05"), "2026-11-02")
	eq(t, MondayOf("2026-11-08"), "2026-11-02") // Sunday belongs to the week before
	eq(t, MondayOf("2027-01-01"), "2026-12-28") // across a year boundary
}

func TestAddDaysAndWeeksHandleMonthAndDstBoundaries(t *testing.T) {
	eq(t, AddDays("2026-11-30", 1), "2026-12-01")
	eq(t, AddWeeks("2026-10-19", 1), "2026-10-26") // DST ends on 2026-10-25
	eq(t, AddWeeks("2026-11-02", -2), "2026-10-19")
}

func TestWeeksBetweenIsAbsoluteAndCountsWholeWeeks(t *testing.T) {
	eq(t, WeeksBetween("2026-11-02", "2026-11-23"), 3)
	eq(t, WeeksBetween("2026-11-23", "2026-11-02"), 3)
	eq(t, WeeksBetween("2026-11-02", "2026-11-02"), 0)
	eq(t, WeeksBetween("2026-10-19", "2026-11-09"), 3) // clocks go back on 2026-10-25
	eq(t, WeeksBetween("2026-03-16", "2026-04-06"), 3) // clocks go forward on 2026-03-29
}

func TestTodayUsesTheClocksZone(t *testing.T) {
	ams, err := time.LoadLocation("Europe/Amsterdam")
	if err != nil {
		t.Skip("no tzdata:", err)
	}
	// 23:30 UTC on 21 November is already 22 November in Amsterdam.
	now := time.Date(2026, 11, 21, 23, 30, 0, 0, time.UTC)
	eq(t, Today(now), "2026-11-21")
	eq(t, Today(now.In(ams)), "2026-11-22")
}

func TestDefaultWindowCoversOneWeekBeforeAndSixAfter(t *testing.T) {
	w := DefaultWindow("2026-11-02")
	eq(t, len(w), 8)
	eq(t, w[0], "2026-10-26")
	eq(t, w[7], "2026-12-14")
}

func TestDateRangeRunsFromFirstMondayToLastSunday(t *testing.T) {
	s, e := DateRange([]string{"2026-11-16", "2026-11-02", "2026-11-09"})
	eq(t, s, "2026-11-02")
	eq(t, e, "2026-11-22")
}

// VER-ECH-104 (REQ-DSH-004)
func TestChunksFitTheBackendRangeLimit(t *testing.T) {
	var weeks []string
	for i := range 16 {
		weeks = append(weeks, AddWeeks("2026-09-07", i))
	}
	sorted := slices.Clone(weeks)
	rand.Shuffle(len(weeks), func(i, j int) { weeks[i], weeks[j] = weeks[j], weeks[i] })
	chunks := ChunkWeekStarts(weeks, MaxRequestWeeks)
	eq(t, len(chunks), 2)
	eq(t, len(chunks[0]), 12)
	eq(t, len(chunks[1]), 4)
	if !slices.Equal(slices.Concat(chunks...), sorted) {
		t.Errorf("chunks %v", chunks)
	}
	for _, c := range chunks {
		s, e := DateRange(c)
		if WeeksBetween(s, MondayOf(e)) >= MaxRequestWeeks {
			t.Errorf("chunk %s..%s too long", s, e)
		}
	}
}

func TestChunksSplitOnGapsAndDropDuplicates(t *testing.T) {
	c := ChunkWeekStarts([]string{"2026-11-02", "2027-03-01", "2026-11-02", "2026-11-09"}, MaxRequestWeeks)
	eq(t, len(c), 2)
	if !slices.Equal(c[0], []string{"2026-11-02", "2026-11-09"}) || !slices.Equal(c[1], []string{"2027-03-01"}) {
		t.Errorf("got %v", c)
	}
	eq(t, len(ChunkWeekStarts(nil, MaxRequestWeeks)), 0)
}

func TestKeepsWeeksNearTodayOrTheViewedWeek(t *testing.T) {
	today := "2026-11-16"
	eq(t, ShouldKeepWeek("2026-09-21", today, today), true)  // 8 weeks back
	eq(t, ShouldKeepWeek("2026-09-14", today, today), false) // 9 weeks back
	eq(t, ShouldKeepWeek("2027-01-11", today, today), true)  // 8 weeks ahead
	eq(t, ShouldKeepWeek("2027-02-15", today, today), false)
	eq(t, ShouldKeepWeek("2027-02-15", today, "2027-03-01"), true) // near the viewed week
}

// VER-ECH-106 (REQ-DSH-006)
func TestDayTracker(t *testing.T) {
	clock := "2026-11-21"
	d := NewDayTracker(func() string { return clock })
	eq(t, d.IsOutdated(), false) // nothing shown yet
	eq(t, d.MarkShown(), "2026-11-21")
	eq(t, d.IsOutdated(), false)
	clock = "2026-11-22"
	eq(t, d.IsOutdated(), true)
	eq(t, d.MarkShown(), "2026-11-22")
	eq(t, d.IsOutdated(), false)
}

// VER-ECH-122 (REQ-DSH-022, REQ-DSH-026)
func TestWaitingTaskIsNeitherDoneNorOpen(t *testing.T) {
	eq(t, State(TodoItem{WaitingForApproval: true}), Waiting)
	eq(t, State(TodoItem{}), Open)
	eq(t, State(TodoItem{Completed: true}), Done)
	eq(t, State(TodoItem{Completed: true, WaitingForApproval: true}), Done) // approved: done wins
}

func TestWaitingTaskHasNoDoneButton(t *testing.T) {
	eq(t, OffersDoneButton(TodoItem{WaitingForApproval: true}), false)
	eq(t, OffersDoneButton(TodoItem{Completed: true}), false)
	eq(t, OffersDoneButton(TodoItem{}), true)
}

func TestApprovalMessageAfterCompleting(t *testing.T) {
	eq(t, CompletionOf("waiting"), CompletedWaiting)
	eq(t, CompletionOf("done"), CompletedDone)
	eq(t, CompletionOf(""), CompletedDone) // an older backend
	eq(t, MessageAfter(CompletedWaiting), "De taak wordt na bevestiging afgemeld")
	eq(t, MessageAfter(CompletedDone), "")
}
