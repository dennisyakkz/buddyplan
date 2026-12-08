// Package glance writes the glance file: what the device's home screen shows of the app's tasks and
// agenda (REQ-ECH-021, PROTOCOL.md "The glance file", format 1).
//
// The file is a contract with the TECHO5 OS. A change to what lands in it must be reported to the OS
// side (echo_dashboard/CLAUDE.md, "The glance file is a contract with the OS").
package glance

import (
	"bytes"
	"encoding/json"
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/palette"
)

const (
	// Format is the glance format written.
	Format = 1
	// FileName is the file in the share directory.
	FileName = "glance.json"
	// MaxDays is how many days the file holds at most, today included.
	MaxDays = 7
	// MaxSize is the largest file the device reads.
	MaxSize = 256 << 10
	// Refresh is the longest the file goes without being written while the app runs, so that
	// updated_at shows the app is alive.
	Refresh = 10 * time.Minute
)

// File is the glance file.
type File struct {
	Format    int     `json:"format"`
	App       string  `json:"app"`
	UpdatedAt string  `json:"updated_at"`
	SyncedAt  *string `json:"synced_at"`
	Offline   bool    `json:"offline"`
	Days      []Day   `json:"days"`
}

// Day is one date's tasks and agenda.
type Day struct {
	Date   string   `json:"date"`
	Tasks  []Task   `json:"tasks"`
	Agenda []Agenda `json:"agenda"`
}

// Task is a task occurrence.
type Task struct {
	ID        string  `json:"id"`
	Title     string  `json:"title"`
	State     string  `json:"state"` // open, done or waiting
	Icon      string  `json:"icon"`
	Color     *string `json:"color"`      // the person's colour in the app's light mode
	ColorDark *string `json:"color_dark"` // and in its dark mode
	Person    *string `json:"person"`
}

// Agenda is an agenda item on one date.
type Agenda struct {
	Title     string  `json:"title"`
	Start     *string `json:"start"`
	End       *string `json:"end"`
	Person    *string `json:"person"`
	Color     *string `json:"color"`      // the person's colour in the app's light mode
	ColorDark *string `json:"color_dark"` // and in its dark mode
}

// Input is what the file is made from.
type Input struct {
	Bundle data.Bundle
	Today  string    // the local date, YYYY-MM-DD
	Synced time.Time // when the data was last fresh from the server; zero when never
	// Offline: the last try to reach the server failed.
	Offline bool
	// Shown says whether a person's tasks are shown (REQ-DSH-016); every person's when nil.
	Shown func(personID int) bool
	// TaskLabel is the colour label of a task's person, "" without one.
	TaskLabel func(data.CachedTask) string
}

// Build makes the file, without updated_at.
func Build(in Input) File {
	f := File{Format: Format, App: "Buddyplan", Offline: in.Offline, Days: []Day{}}
	if !in.Synced.IsZero() {
		s := in.Synced.Format(time.RFC3339)
		f.SyncedAt = &s
	}
	for i := 0; i < MaxDays; i++ {
		date := data.AddDays(in.Today, i)
		week, ok := in.Bundle.Weeks[data.MondayOf(date)]
		if !ok {
			continue // a day without data is left out
		}
		f.Days = append(f.Days, Day{Date: date, Tasks: tasks(in, date), Agenda: agenda(week, date)})
	}
	return f
}

func tasks(in Input, date string) []Task {
	out := []Task{}
	for _, t := range in.Bundle.Tasks {
		if t.Date != date {
			continue
		}
		if t.PersonID != nil && in.Shown != nil && !in.Shown(*t.PersonID) {
			continue
		}
		state := "open"
		switch {
		case t.Completed:
			state = "done"
		case t.WaitingForApproval:
			state = "waiting"
		}
		var label string
		if in.TaskLabel != nil {
			label = in.TaskLabel(t)
		}
		out = append(out, Task{
			ID: t.ID, Title: t.Title, State: state, Icon: icon(t.Icon),
			Color: swatch(label), ColorDark: swatchDark(label),
		})
	}
	return out
}

func agenda(week data.WeekCalendar, date string) []Agenda {
	day := weekdayIndex(date)
	out := []Agenda{}
	for _, e := range data.DayEvents(week.Calendar, day, "") {
		label := palette.ResolveLabel(e.Item.Color, e.Item.ColorLabel)
		out = append(out, Agenda{
			Title:     e.Item.DisplayTitle(),
			Start:     optional(e.Item.StartTime),
			End:       optional(e.Item.EndTime),
			Person:    optional(e.Person),
			Color:     swatch(label),
			ColorDark: swatchDark(label),
		})
	}
	return out
}

// weekdayIndex is 0 for Monday .. 6 for Sunday.
func weekdayIndex(date string) int {
	t, err := time.Parse("2006-01-02", date)
	if err != nil {
		return -1
	}
	return (int(t.Weekday()) + 6) % 7
}

// icon is the Material Symbols name of a task icon: the backend's "md:" prefix dropped, check_circle
// for the default. Other names (such as "custom:kliko-restafval") stay: the device draws a bullet for
// a name it has no glyph for.
func icon(name string) string {
	name = strings.TrimSpace(name)
	if name == "" || name == "default" {
		return "check_circle"
	}
	return strings.TrimPrefix(name, "md:")
}

func swatch(label string) *string {
	if hex, ok := palette.AccentHex(label); ok {
		return &hex
	}
	return nil
}

func swatchDark(label string) *string {
	if hex, ok := palette.DarkAccentHex(label); ok {
		return &hex
	}
	return nil
}

func optional(s string) *string {
	if s = strings.TrimSpace(s); s == "" {
		return nil
	}
	return &s
}

// Writer keeps the glance file in its directory up to date. Its methods may be called from any
// goroutine. Without a directory (protocol 1) it does nothing.
type Writer struct {
	Dir string
	Now func() time.Time

	mu        sync.Mutex
	last      []byte // the last file written, without updated_at
	lastDay   string
	lastWrite time.Time
}

// Update writes f when its content changed, on a new day, or when the file is Refresh old; it returns
// whether it wrote.
func (w *Writer) Update(f File) (bool, error) {
	if w.Dir == "" {
		return false, nil
	}
	w.mu.Lock()
	defer w.mu.Unlock()
	now := w.Now()
	f.UpdatedAt = ""
	content, err := json.Marshal(f)
	if err != nil {
		return false, err
	}
	day := now.Format("2006-01-02")
	if w.last != nil && bytes.Equal(content, w.last) && day == w.lastDay && now.Sub(w.lastWrite) < Refresh {
		return false, nil
	}
	f.UpdatedAt = now.Format(time.RFC3339)
	b, err := fit(f)
	if err != nil {
		return false, err
	}
	if err := writeFile(filepath.Join(w.Dir, FileName), b); err != nil {
		return false, err
	}
	w.last, w.lastDay, w.lastWrite = content, day, now
	return true, nil
}

// Remove deletes the file: the app has nothing to show.
func (w *Writer) Remove() error {
	if w.Dir == "" {
		return nil
	}
	w.mu.Lock()
	defer w.mu.Unlock()
	w.last = nil
	err := os.Remove(filepath.Join(w.Dir, FileName))
	if errors.Is(err, fs.ErrNotExist) {
		return nil
	}
	return err
}

// fit encodes f, dropping the last days until it is at most MaxSize.
func fit(f File) ([]byte, error) {
	for {
		b, err := json.MarshalIndent(f, "", "  ")
		if err != nil || len(b) <= MaxSize || len(f.Days) == 0 {
			return b, err
		}
		f.Days = f.Days[:len(f.Days)-1]
	}
}

// writeFile puts b at path through a file beside it, synced, renamed into place, mode 0644.
func writeFile(path string, b []byte) error {
	f, err := os.CreateTemp(filepath.Dir(path), FileName+".*.part")
	if err != nil {
		return err
	}
	tmp := f.Name()
	defer os.Remove(tmp) // gone after the rename; cleans up otherwise
	if _, err := f.Write(b); err != nil {
		f.Close()
		return err
	}
	if err := f.Chmod(0o644); err != nil {
		f.Close()
		return err
	}
	if err := f.Sync(); err != nil {
		f.Close()
		return err
	}
	if err := f.Close(); err != nil {
		return err
	}
	if err := os.Rename(tmp, path); err != nil {
		return err
	}
	if d, err := os.Open(filepath.Dir(path)); err == nil {
		_ = d.Sync()
		d.Close()
	}
	return nil
}
