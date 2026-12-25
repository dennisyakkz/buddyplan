package announce

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestValidID(t *testing.T) {
	for id, want := range map[string]bool{
		"r-118": true, "now_12_3": true, "": false, "a.b": false, "../x": false,
		"x" + string(make([]byte, 64)): false,
	} {
		if got := ValidID(id); got != want {
			t.Errorf("ValidID(%q) = %v", id, got)
		}
	}
}

func TestPutWritesSpeechThenAnnouncement(t *testing.T) {
	w := &Writer{Dir: t.TempDir()}
	exp := time.Date(2026, 12, 22, 7, 31, 0, 0, time.FixedZone("CET", 3600))
	err := w.Put(Announcement{ID: "r-1", Sound: SoundReminder, Speech: []byte("RIFF"), Page: true,
		Priority: PriorityAlarm, ExpiresAt: exp})
	if err != nil {
		t.Fatal(err)
	}
	dir := filepath.Join(w.Dir, SubDir)
	data, err := os.ReadFile(filepath.Join(dir, "r-1.json"))
	if err != nil {
		t.Fatal(err)
	}
	var got map[string]any
	if err := json.Unmarshal(data, &got); err != nil {
		t.Fatal(err)
	}
	want := map[string]any{"format": 1.0, "sound": "reminder", "speech": "speech-r-1.wav", "page": true,
		"priority": "alarm", "expires_at": "2026-12-22T07:31:00+01:00"}
	for k, v := range want {
		if got[k] != v {
			t.Errorf("%s = %v, want %v", k, got[k], v)
		}
	}
	if b, _ := os.ReadFile(filepath.Join(dir, "speech-r-1.wav")); string(b) != "RIFF" {
		t.Errorf("speech = %q", b)
	}
	entries, _ := os.ReadDir(dir)
	if len(entries) != 2 {
		t.Errorf("left %d files, want 2 (no temporary files)", len(entries))
	}
}

func TestPutRefuses(t *testing.T) {
	w := &Writer{Dir: t.TempDir()}
	if w.Put(Announcement{ID: "a.b", Sound: SoundDone}) == nil {
		t.Error("a bad id was taken")
	}
	if w.Put(Announcement{ID: "x"}) == nil {
		t.Error("an announcement with nothing to do was taken")
	}
	if w.Put(Announcement{ID: "x", Speech: make([]byte, MaxSpeech+1)}) == nil {
		t.Error("too much speech was taken")
	}
}

func TestPutKeepsAFewWaiting(t *testing.T) {
	w := &Writer{Dir: t.TempDir()}
	for i, id := range []string{"a", "b", "c"} {
		if err := w.Put(Announcement{ID: id, Page: true}); err != nil {
			t.Fatal(i, err)
		}
	}
	if err := w.Put(Announcement{ID: "a", Page: true}); err != nil {
		t.Errorf("putting a waiting one again: %v", err)
	}
	if err := w.Put(Announcement{ID: "d", Page: true}); err != ErrFull {
		t.Errorf("a fourth: %v, want ErrFull", err)
	}
	ids, _ := w.Waiting()
	if len(ids) != 3 {
		t.Errorf("waiting %v", ids)
	}
}

func TestResultsAreReadAndDeleted(t *testing.T) {
	w := &Writer{Dir: t.TempDir()}
	dir := filepath.Join(w.Dir, SubDir)
	os.MkdirAll(dir, 0o755)
	os.WriteFile(filepath.Join(dir, "r-2.result.json"),
		[]byte(`{"format":1,"id":"r-2","status":"dropped","reason":"quiet_hours","page":true,"at":"x"}`), 0o644)
	os.WriteFile(filepath.Join(dir, "r-1.result.json"), []byte(`{"format":1,"status":"played"}`), 0o644)
	os.WriteFile(filepath.Join(dir, "bad.result.json"), []byte(`{`), 0o644)
	got, err := w.Results()
	if err != nil {
		t.Fatal(err)
	}
	if len(got) != 2 || got[0].ID != "r-1" || !got[0].Delivered() || got[1].Reason != "quiet_hours" || got[1].Delivered() {
		t.Errorf("results %+v", got)
	}
	entries, _ := os.ReadDir(dir)
	if len(entries) != 0 {
		t.Errorf("%d files left", len(entries))
	}
	if ids, _ := w.Waiting(); len(ids) != 0 {
		t.Errorf("results counted as waiting: %v", ids)
	}
}

func TestClear(t *testing.T) {
	w := &Writer{Dir: t.TempDir()}
	w.Put(Announcement{ID: "a", Speech: []byte("RIFF")})
	os.WriteFile(filepath.Join(w.Dir, SubDir, "b.result.json"), []byte(`{}`), 0o644)
	if err := w.Clear(); err != nil {
		t.Fatal(err)
	}
	entries, _ := os.ReadDir(filepath.Join(w.Dir, SubDir))
	if len(entries) != 0 {
		t.Errorf("%d files left", len(entries))
	}
}

func TestNoDirectoryIsEmpty(t *testing.T) {
	w := &Writer{Dir: t.TempDir()}
	if ids, err := w.Waiting(); err != nil || ids != nil {
		t.Errorf("Waiting = %v, %v", ids, err)
	}
	if r, err := w.Results(); err != nil || r != nil {
		t.Errorf("Results = %v, %v", r, err)
	}
	if err := w.Clear(); err != nil {
		t.Error(err)
	}
}
