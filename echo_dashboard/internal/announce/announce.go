// Package announce has the device play a sound and a spoken message and bring up the app's page, through
// announcement files in the share directory (REQ-ECH-070, PROTOCOL.md "Announcements", protocol 7,
// format 1), and reads back what became of each.
//
// The files are a contract with the TECHO5 OS. A change to what lands in them must be reported to the OS
// side (echo_dashboard/CLAUDE.md).
package announce

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"time"
)

const (
	// Format is the announcement format written.
	Format = 1
	// SubDir is the directory in the share directory.
	SubDir = "announce"
	// MaxWaiting is the most announcements the app keeps waiting itself; the device takes 10.
	MaxWaiting = 3
	// MaxSpeech is the largest speech file the device plays.
	MaxSpeech = 3 << 20
)

// The device's own sounds.
const (
	SoundAttention = "attention"
	SoundReminder  = "reminder"
	SoundDone      = "done"
	SoundTimer     = "timer"
)

// The priorities.
const (
	PriorityLow    = "low"
	PriorityNormal = "normal"
	PriorityAlarm  = "alarm"
)

// The statuses of a result.
const (
	StatusPlayed  = "played"
	StatusDropped = "dropped"
	StatusExpired = "expired"
	StatusRefused = "refused"
)

var idPattern = regexp.MustCompile(`^[A-Za-z0-9_-]{1,64}$`)

// ValidID reports whether id may name an announcement.
func ValidID(id string) bool { return idPattern.MatchString(id) }

// Announcement is one thing for the device to play.
type Announcement struct {
	ID        string
	Sound     string    // one of the Sound constants, or ""
	Speech    []byte    // a WAV file, 16-bit PCM mono 16 or 24 kHz, or nil
	Page      bool      // bring up the app's page
	Priority  string    // one of the Priority constants, or "" for normal
	ExpiresAt time.Time // zero for none
}

type file struct {
	Format    int    `json:"format"`
	Sound     string `json:"sound,omitempty"`
	Speech    string `json:"speech,omitempty"`
	Page      bool   `json:"page"`
	Priority  string `json:"priority,omitempty"`
	ExpiresAt string `json:"expires_at,omitempty"`
}

// Result is what became of an announcement.
type Result struct {
	Format int    `json:"format"`
	ID     string `json:"id"`
	Status string `json:"status"`
	Reason string `json:"reason"`
	Page   bool   `json:"page"`
	At     string `json:"at"`
}

// Delivered reports whether the announcement was heard (or its page came up).
func (r Result) Delivered() bool { return r.Status == StatusPlayed }

// ErrFull is returned by Put while MaxWaiting announcements wait.
var ErrFull = errors.New("announce: too many announcements waiting")

// Writer writes announcements into Dir/announce, Dir being the share directory.
type Writer struct {
	Dir string
}

func (w *Writer) dir() string { return filepath.Join(w.Dir, SubDir) }

func speechName(id string) string { return "speech-" + id + ".wav" }

// writeFile writes data beside its place, then renames it there, so the device never sees half of it.
func writeFile(path string, data []byte) error {
	tmp, err := os.CreateTemp(filepath.Dir(path), ".tmp-*")
	if err != nil {
		return err
	}
	if _, err := tmp.Write(data); err != nil {
		tmp.Close()
		os.Remove(tmp.Name())
		return err
	}
	if err := tmp.Close(); err != nil {
		os.Remove(tmp.Name())
		return err
	}
	if err := os.Chmod(tmp.Name(), 0o644); err != nil {
		os.Remove(tmp.Name())
		return err
	}
	if err := os.Rename(tmp.Name(), path); err != nil {
		os.Remove(tmp.Name())
		return err
	}
	return nil
}

// Waiting lists the ids of the announcements the device has not finished.
func (w *Writer) Waiting() ([]string, error) {
	entries, err := os.ReadDir(w.dir())
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var ids []string
	for _, e := range entries {
		name := e.Name()
		if strings.HasSuffix(name, ".result.json") || !strings.HasSuffix(name, ".json") {
			continue
		}
		if id := strings.TrimSuffix(name, ".json"); ValidID(id) {
			ids = append(ids, id)
		}
	}
	sort.Strings(ids)
	return ids, nil
}

// Put writes an announcement: its speech first, then the announcement itself.
func (w *Writer) Put(a Announcement) error {
	if !ValidID(a.ID) {
		return fmt.Errorf("announce: bad id %q", a.ID)
	}
	if a.Sound == "" && len(a.Speech) == 0 && !a.Page {
		return errors.New("announce: nothing to do")
	}
	if len(a.Speech) > MaxSpeech {
		return errors.New("announce: speech too large")
	}
	if err := os.MkdirAll(w.dir(), 0o755); err != nil {
		return err
	}
	waiting, err := w.Waiting()
	if err != nil {
		return err
	}
	for _, id := range waiting {
		if id == a.ID {
			return nil // already there
		}
	}
	if len(waiting) >= MaxWaiting {
		return ErrFull
	}
	f := file{Format: Format, Sound: a.Sound, Page: a.Page, Priority: a.Priority}
	if !a.ExpiresAt.IsZero() {
		f.ExpiresAt = a.ExpiresAt.Format(time.RFC3339)
	}
	if len(a.Speech) > 0 {
		f.Speech = speechName(a.ID)
		if err := writeFile(filepath.Join(w.dir(), f.Speech), a.Speech); err != nil {
			return err
		}
	}
	data, err := json.Marshal(f)
	if err != nil {
		return err
	}
	if err := writeFile(filepath.Join(w.dir(), a.ID+".json"), data); err != nil {
		if f.Speech != "" {
			os.Remove(filepath.Join(w.dir(), f.Speech))
		}
		return err
	}
	return nil
}

// Results reads the result files and deletes them. A result file that cannot be read is deleted too and
// left out; one whose id is missing gets it from its name.
func (w *Writer) Results() ([]Result, error) {
	entries, err := os.ReadDir(w.dir())
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var out []Result
	for _, e := range entries {
		name := e.Name()
		if !strings.HasSuffix(name, ".result.json") {
			continue
		}
		path := filepath.Join(w.dir(), name)
		data, err := os.ReadFile(path)
		os.Remove(path)
		if err != nil {
			continue
		}
		var r Result
		if json.Unmarshal(data, &r) != nil {
			continue
		}
		if r.ID == "" {
			r.ID = strings.TrimSuffix(name, ".result.json")
		}
		out = append(out, r)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].ID < out[j].ID })
	return out, nil
}

// Clear removes the app's waiting announcements and their speech, and any results: on logout or a server
// change, so nothing of the last account is played or reported.
func (w *Writer) Clear() error {
	entries, err := os.ReadDir(w.dir())
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	if err != nil {
		return err
	}
	for _, e := range entries {
		name := e.Name()
		if strings.HasSuffix(name, ".json") || (strings.HasPrefix(name, "speech-") && strings.HasSuffix(name, ".wav")) {
			os.Remove(filepath.Join(w.dir(), name))
		}
	}
	return nil
}
