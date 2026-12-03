package data

import "testing"

// VER-ECH-123
func TestDayTitle(t *testing.T) {
	for _, c := range []struct {
		day  WeekDay
		want string
	}{
		{WeekDay{Day: "Ma", Date: "3 dec", ISO: "2026-12-07"}, "Maandag 7 december"},
		{WeekDay{ISO: "2027-01-03"}, "Zondag 3 januari"},
		{WeekDay{Day: "Wo", Date: "9 dec", ISO: ""}, "Wo 9 dec"},
	} {
		if got := DayTitle(c.day); got != c.want {
			t.Errorf("DayTitle(%v) = %q, want %q", c.day, got, c.want)
		}
	}
}

// VER-ECH-123
func TestDayEventsOrderAndFilter(t *testing.T) {
	people := []PersonCalendar{
		{Name: "Kind A", Tuesday: []CalendarItem{{Text: "Zwemmen", StartTime: "16:00"}, {Text: "Verjaardag"}}},
		{Name: "Kind B", Tuesday: []CalendarItem{{Text: "Voetbal", StartTime: "09:30"}, {Text: "afval"}}},
	}
	got := DayEvents(people, 1, "")
	want := []string{"afval", "Verjaardag", "Voetbal", "Zwemmen"}
	if len(got) != len(want) {
		t.Fatalf("got %d events, want %d", len(got), len(want))
	}
	for i, w := range want {
		if got[i].Item.DisplayTitle() != w {
			t.Errorf("event %d = %q, want %q", i, got[i].Item.DisplayTitle(), w)
		}
	}
	only := DayEvents(people, 1, "Kind B")
	if len(only) != 2 || only[0].Person != "Kind B" || only[1].Person != "Kind B" {
		t.Errorf("filtered to Kind B: %+v", only)
	}
	if DayEvents(people, 0, "") != nil {
		t.Error("Monday has no events")
	}
}
