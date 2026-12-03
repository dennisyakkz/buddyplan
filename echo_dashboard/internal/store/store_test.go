package store

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
)

// VER-ECH-020 (REQ-ECH-020)
func TestSettingsAndCacheRoundTrip(t *testing.T) {
	s := Store{Dir: t.TempDir()}
	st, err := s.LoadSettings()
	if err != nil {
		t.Fatal(err)
	}
	if st.DeviceID == "" || st.TimeZone != DefaultTimeZone {
		t.Fatalf("new settings %+v", st)
	}
	st.ServerURL, st.Token, st.UserColors = "https://planner.example", "tok", map[int]string{3: "groen"}
	if err := s.SaveSettings(st); err != nil {
		t.Fatal(err)
	}
	again, err := s.LoadSettings()
	if err != nil {
		t.Fatal(err)
	}
	if again.DeviceID != st.DeviceID || again.Token != "tok" || again.UserColors[3] != "groen" {
		t.Errorf("read back %+v", again)
	}

	c := Cache{Etag: "e1", Bundle: data.Bundle{
		Tasks: []data.CachedTask{{ID: "7", Title: "Tafel dekken", Date: "2026-11-21"}},
		Weeks: map[string]data.WeekCalendar{"2026-11-16": {WeekDays: []data.WeekDay{{Day: "ma", ISO: "2026-11-16"}}}},
	}}
	if err := s.SaveCache(c); err != nil {
		t.Fatal(err)
	}
	got, err := s.LoadCache()
	if err != nil {
		t.Fatal(err)
	}
	if got.Etag != "e1" || len(got.Bundle.Tasks) != 1 || got.Bundle.Weeks["2026-11-16"].WeekDays[0].ISO != "2026-11-16" {
		t.Errorf("cache read back %+v", got)
	}
}

// VER-ECH-020 (REQ-ECH-020): a write that never got to its rename leaves the old file as it was.
func TestInterruptedWriteLeavesThePreviousFile(t *testing.T) {
	s := Store{Dir: t.TempDir()}
	if err := s.SaveCache(Cache{Etag: "old"}); err != nil {
		t.Fatal(err)
	}
	// What a power cut before the rename leaves behind: a half-written temporary file.
	if err := os.WriteFile(filepath.Join(s.Dir, cacheFile+".123.part"), []byte(`{"etag":"ne`), 0o600); err != nil {
		t.Fatal(err)
	}
	got, err := s.LoadCache()
	if err != nil || got.Etag != "old" {
		t.Errorf("got %+v, %v", got, err)
	}
	// And a successful write leaves no temporary file of its own.
	if err := s.SaveCache(Cache{Etag: "new"}); err != nil {
		t.Fatal(err)
	}
	parts, _ := filepath.Glob(filepath.Join(s.Dir, "*.part"))
	if len(parts) != 1 {
		t.Errorf("temporary files %v", parts)
	}
}

func TestMissingFilesAreEmpty(t *testing.T) {
	s := Store{Dir: filepath.Join(t.TempDir(), "nog-niet")}
	if c, err := s.LoadCache(); err != nil || c.Etag != "" {
		t.Errorf("%+v %v", c, err)
	}
	if err := s.ClearCache(); err != nil {
		t.Error(err)
	}
}
