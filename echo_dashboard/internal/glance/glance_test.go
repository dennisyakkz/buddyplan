package glance

import (
	"bytes"
	"encoding/json"
	"flag"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
)

var update = flag.Bool("update", false, "rewrite the golden files")

var cet = time.FixedZone("CET", 3600)

func person(id int) *int { return &id }

// testInput is Friday 18 December 2026, with data for that week, the next and the one after.
func testInput() Input {
	week := func(monday string, cal []data.PersonCalendar) data.WeekCalendar {
		var days []data.WeekDay
		for i := range 7 {
			days = append(days, data.WeekDay{Day: "dag", Date: "datum", ISO: data.AddDays(monday, i)})
		}
		return data.WeekCalendar{WeekDays: days, Calendar: cal}
	}
	return Input{
		Today:  "2026-12-18",
		Synced: time.Date(2026, 12, 18, 14, 2, 41, 0, cet),
		Bundle: data.Bundle{
			Tasks: []data.CachedTask{
				{ID: "1", Title: "Vaatwasser uitruimen", Icon: "md:kitchen", PersonID: person(1), ProfileColor: "groen", Date: "2026-12-18"},
				{ID: "2", Title: "Tanden poetsen", Icon: "default", PersonID: person(1), ProfileColor: "groen", Date: "2026-12-18", Completed: true},
				{ID: "3", Title: "Kamer opruimen", Icon: "md:bed", PersonID: person(1), ProfileColor: "groen", Date: "2026-12-18", WaitingForApproval: true, NeedsApproval: true},
				{ID: "4", Title: "Verborgen taak", Icon: "md:pets", PersonID: person(2), ProfileColor: "rood", Date: "2026-12-18"},
				{ID: "5", Title: "Kliko buiten", Icon: "custom:kliko-restafval", Date: "2026-12-19"},
				{ID: "6", Title: "Te ver weg", Date: "2026-12-28"},
			},
			Weeks: map[string]data.WeekCalendar{
				"2026-12-14": week("2026-12-14", []data.PersonCalendar{
					{
						Name: "Person A",
						Friday: []data.CalendarItem{
							{Title: "Voetbal thuis tegen SV Other JO15-2", StartTime: "10:30", EndTime: "12:00", ColorLabel: "blauw"},
							{Title: "Feest", StartTime: "22:00", EndTime: "01:00", ColorLabel: "paars"},
							{Title: "Weekend weg", StartTime: "19:00", ColorLabel: "teal"},
							{Text: "Verjaardag oma"},
						},
						Saturday: []data.CalendarItem{{Title: "Weekend weg", ColorLabel: "teal"}},
						Sunday:   []data.CalendarItem{{Title: "Weekend weg", EndTime: "16:00", ColorLabel: "teal"}},
					},
					{Name: "Person B", Friday: []data.CalendarItem{{Title: "Tandarts", StartTime: "09:00", Color: "#e74c3c"}}},
				}),
				"2026-12-21": week("2026-12-21", []data.PersonCalendar{{Name: "Person A", Monday: []data.CalendarItem{{Title: "Vakantie"}}}}),
				"2026-12-28": week("2026-12-28", []data.PersonCalendar{{Name: "Person A", Monday: []data.CalendarItem{{Title: "Te ver weg"}}}}),
			},
		},
		Shown:     func(id int) bool { return id != 2 },
		TaskLabel: func(t data.CachedTask) string { return t.ProfileColor },
	}
}

func clock(t time.Time) func() time.Time { return func() time.Time { return t } }

// VER-ECH-021 (REQ-ECH-021): the file's content, against a golden file that also keeps to the
// protocol's rules for format 1.
func TestGlanceGolden(t *testing.T) {
	dir := t.TempDir()
	w := &Writer{Dir: dir, Now: clock(time.Date(2026, 12, 18, 14, 3, 0, 0, cet))}
	if wrote, err := w.Update(Build(testInput())); err != nil || !wrote {
		t.Fatalf("wrote %v, %v", wrote, err)
	}
	got, err := os.ReadFile(filepath.Join(dir, FileName))
	if err != nil {
		t.Fatal(err)
	}
	golden := filepath.Join("testdata", "glance.golden.json")
	if *update {
		if err := os.WriteFile(golden, got, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	want, err := os.ReadFile(golden)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(got, want) {
		t.Errorf("glance.json differs from %s (go test -run TestGlanceGolden -update to rewrite):\n%s", golden, got)
	}
	if info, err := os.Stat(filepath.Join(dir, FileName)); err != nil || info.Mode().Perm() != 0o644 {
		t.Errorf("mode %v, %v", info.Mode(), err)
	}
	checkProtocol(t, want)
}

// checkProtocol checks the protocol's rules for a format 1 file (PROTOCOL.md, "The glance file").
func checkProtocol(t *testing.T, b []byte) {
	t.Helper()
	if len(b) > MaxSize {
		t.Errorf("%d bytes", len(b))
	}
	for _, secret := range []string{"token", "http", "server", "pin"} {
		if bytes.Contains(bytes.ToLower(b), []byte(secret)) {
			t.Errorf("the file mentions %q", secret)
		}
	}
	var f File
	dec := json.NewDecoder(bytes.NewReader(b))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&f); err != nil {
		t.Fatal(err)
	}
	if f.Format != 1 || f.App == "" {
		t.Errorf("format %d, app %q", f.Format, f.App)
	}
	if _, err := time.Parse(time.RFC3339, f.UpdatedAt); err != nil {
		t.Errorf("updated_at: %v", err)
	}
	if len(f.Days) == 0 || len(f.Days) > MaxDays {
		t.Errorf("%d days", len(f.Days))
	}
	hhmm := regexp.MustCompile(`^([01][0-9]|2[0-3]):[0-5][0-9]$`)
	hex := regexp.MustCompile(`^#[0-9A-Fa-f]{6}$`)
	prev := ""
	for _, d := range f.Days {
		if d.Date <= prev {
			t.Errorf("days not ascending at %s", d.Date)
		}
		prev = d.Date
		for _, k := range d.Tasks {
			if k.State != "open" && k.State != "done" && k.State != "waiting" {
				t.Errorf("task %s state %q", k.ID, k.State)
			}
			for _, c := range []*string{k.Color, k.ColorDark} {
				if c != nil && !hex.MatchString(*c) {
					t.Errorf("task %s color %q", k.ID, *c)
				}
			}
		}
		for _, a := range d.Agenda {
			for _, tm := range []*string{a.Start, a.End} {
				if tm != nil && !hhmm.MatchString(*tm) {
					t.Errorf("%s: time %q", a.Title, *tm)
				}
			}
			for _, c := range []*string{a.Color, a.ColorDark} {
				if c != nil && !hex.MatchString(*c) {
					t.Errorf("%s: color %q", a.Title, *c)
				}
			}
		}
	}
}

// VER-ECH-021 (REQ-ECH-021): written when the content changes, on a new day, or after Refresh;
// otherwise left alone.
func TestGlanceWrittenOnlyWhenNeeded(t *testing.T) {
	dir := t.TempDir()
	now := time.Date(2026, 12, 18, 14, 0, 0, 0, cet)
	w := &Writer{Dir: dir, Now: func() time.Time { return now }}
	in := testInput()
	write := func(what string, want bool) {
		t.Helper()
		wrote, err := w.Update(Build(in))
		if err != nil || wrote != want {
			t.Errorf("%s: wrote %v (%v), want %v", what, wrote, err, want)
		}
	}
	write("first", true)
	now = now.Add(time.Minute)
	write("the same a minute later", false)
	now = now.Add(Refresh)
	write("the same after Refresh", true)
	in.Offline = true
	write("offline", true)
	in.Bundle.Tasks[0].Completed = true
	write("a task done", true)
	now = time.Date(2026, 12, 19, 0, 0, 30, 0, cet)
	write("the same on a new day", true)
}

// VER-ECH-021 (REQ-ECH-021): the days are today and up to 6 more, as far as the cache has them; the
// file stays under MaxSize by dropping the last days.
func TestGlanceDays(t *testing.T) {
	in := testInput()
	f := Build(in)
	if len(f.Days) != 7 || f.Days[0].Date != "2026-12-18" || f.Days[6].Date != "2026-12-24" {
		t.Errorf("days %v .. %v (%d)", f.Days[0].Date, f.Days[len(f.Days)-1].Date, len(f.Days))
	}
	delete(in.Bundle.Weeks, "2026-12-21")
	if f := Build(in); len(f.Days) != 3 {
		t.Errorf("without the next week: %d days", len(f.Days))
	}

	big := Build(testInput())
	long := strings.Repeat("x", MaxSize/4)
	for i := range big.Days {
		big.Days[i].Agenda = append(big.Days[i].Agenda, Agenda{Title: long})
	}
	b, err := fit(big)
	if err != nil || len(b) > MaxSize {
		t.Fatalf("%d bytes, %v", len(b), err)
	}
	var f2 File
	if err := json.Unmarshal(b, &f2); err != nil || len(f2.Days) == 0 || len(f2.Days) >= 7 {
		t.Errorf("%d days, %v", len(f2.Days), err)
	}
}

// VER-ECH-021 (REQ-ECH-021): Remove deletes the file; without a share directory nothing is written.
func TestRemoveAndNoDir(t *testing.T) {
	dir := t.TempDir()
	w := &Writer{Dir: dir, Now: clock(time.Date(2026, 12, 18, 14, 0, 0, 0, cet))}
	if _, err := w.Update(Build(testInput())); err != nil {
		t.Fatal(err)
	}
	if err := w.Remove(); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Join(dir, FileName)); !os.IsNotExist(err) {
		t.Errorf("still there: %v", err)
	}
	if err := w.Remove(); err != nil {
		t.Errorf("a second Remove: %v", err)
	}
	if wrote, err := w.Update(Build(testInput())); err != nil || !wrote {
		t.Errorf("after Remove the next Update writes: %v, %v", wrote, err)
	}

	none := &Writer{Now: time.Now}
	if wrote, err := none.Update(Build(testInput())); wrote || err != nil {
		t.Errorf("without a directory: %v, %v", wrote, err)
	}
	if entries, _ := os.ReadDir("."); len(entries) > 0 {
		for _, e := range entries {
			if e.Name() == FileName {
				t.Error("written to the working directory")
			}
		}
	}
}
