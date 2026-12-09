package data

import (
	"reflect"
	"testing"
)

func weekOf(monday string, persons ...string) Dashboard {
	d := Dashboard{Todo: []TodoItem{{ID: "t"}}}
	for i := range 7 {
		d.WeekDays = append(d.WeekDays, WeekDay{Day: "d", Date: "x", ISO: AddDays(monday, i)})
	}
	for _, p := range persons {
		pc := PersonCalendar{Name: p}
		for i := range 7 {
			pc.setDay(i, []CalendarItem{{Title: p + " " + AddDays(monday, i)}})
		}
		d.Calendar = append(d.Calendar, pc)
	}
	return d
}

// VER-ECH-007 (REQ-ECH-007): three days from the weeks they fall in, also across a week's end.
func TestDaysAcrossWeeks(t *testing.T) {
	weeks := map[string]Dashboard{
		"2026-12-07": weekOf("2026-12-07", "Anna", "Bram"),
		"2026-12-14": weekOf("2026-12-14", "Bram", "Carla"),
	}
	get := func(m string) (Dashboard, bool) { d, ok := weeks[m]; return d, ok }
	d, ok := Days("2026-12-12", 3, get) // Saturday, Sunday, Monday
	if !ok {
		t.Fatal("not found")
	}
	var isos []string
	for _, w := range d.WeekDays {
		isos = append(isos, w.ISO)
	}
	if want := []string{"2026-12-12", "2026-12-13", "2026-12-14"}; !reflect.DeepEqual(isos, want) {
		t.Fatalf("days %v, want %v", isos, want)
	}
	if len(d.Todo) != 1 {
		t.Errorf("tasks %v", d.Todo)
	}
	got := map[string][]string{}
	for _, p := range d.Calendar {
		for i := range 3 {
			for _, it := range p.EventsForDay(i) {
				got[p.Name] = append(got[p.Name], it.Title)
			}
		}
	}
	want := map[string][]string{
		"Anna":  {"Anna 2026-12-12", "Anna 2026-12-13"},
		"Bram":  {"Bram 2026-12-12", "Bram 2026-12-13", "Bram 2026-12-14"},
		"Carla": {"Carla 2026-12-14"},
	}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("items %v, want %v", got, want)
	}
	if len(d.Calendar[2].EventsForDay(0)) != 0 {
		t.Error("Carla has items before her week")
	}
}

// VER-ECH-007 (REQ-ECH-007): a missing or wrong week leaves its days out.
func TestDaysMissingWeek(t *testing.T) {
	get := func(m string) (Dashboard, bool) {
		if m == "2026-12-07" {
			return weekOf("2026-11-30", "Anna"), true // a nearer week, not the one asked for
		}
		return Dashboard{}, false
	}
	if _, ok := Days("2026-12-08", 3, get); ok {
		t.Error("days from the wrong week")
	}
	get2 := func(m string) (Dashboard, bool) {
		if m == "2026-12-07" {
			return weekOf(m, "Anna"), true
		}
		return Dashboard{}, false
	}
	d, ok := Days("2026-12-12", 3, get2)
	if !ok || len(d.WeekDays) != 2 {
		t.Errorf("got %v %d days, want 2", ok, len(d.WeekDays))
	}
}
