// Package store keeps the app's files in its data directory (TECHO5_APP_DATA): the settings, with the
// login token, and the dashboard cache. Each file is written beside its place and then renamed, so a
// power cut leaves the old file or the new one, never half of one (REQ-ECH-020).
package store

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io/fs"
	"os"
	"path/filepath"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
)

const (
	settingsFile = "settings.json"
	cacheFile    = "cache.json"
)

// DefaultTimeZone is the zone "today" is taken in until the settings say otherwise.
const DefaultTimeZone = "Europe/Amsterdam"

// Settings are what the user set on the device, and the login.
type Settings struct {
	ServerURL  string `json:"server_url"`
	Token      string `json:"token,omitempty"`
	LoggedInAs string `json:"logged_in_as,omitempty"`
	DeviceID   string `json:"device_id"`

	PinEnabled bool   `json:"pin_enabled"`
	Pin        string `json:"pin,omitempty"`

	// Per person ID: shown or not, and the colour label (REQ-DSH-025).
	UserEnabled map[int]bool   `json:"user_enabled,omitempty"`
	UserColors  map[int]string `json:"user_colors,omitempty"`

	DarkMode bool   `json:"dark_mode"`
	TimeZone string `json:"time_zone,omitempty"`
}

// Cache is the last dashboard data received, with the server's etag of it.
type Cache struct {
	Etag       string      `json:"etag,omitempty"`
	LastSyncMs int64       `json:"last_sync_ms,omitempty"`
	LastDay    string      `json:"last_day,omitempty"`
	Bundle     data.Bundle `json:"bundle"`
}

// Store is the data directory.
type Store struct{ Dir string }

// LoadSettings reads the settings; without a file it gives new ones with a fresh device ID, which it
// saves at once so the ID stays the same.
func (s Store) LoadSettings() (Settings, error) {
	var st Settings
	err := s.read(settingsFile, &st)
	if errors.Is(err, fs.ErrNotExist) {
		err = nil
	}
	if err != nil {
		return st, err
	}
	if st.DeviceID == "" {
		st.DeviceID = newID()
		if err := s.SaveSettings(st); err != nil {
			return st, err
		}
	}
	if st.TimeZone == "" {
		st.TimeZone = DefaultTimeZone
	}
	return st, nil
}

// SaveSettings writes the settings.
func (s Store) SaveSettings(st Settings) error { return s.write(settingsFile, st) }

// LoadCache reads the cache; without a file it is empty.
func (s Store) LoadCache() (Cache, error) {
	var c Cache
	err := s.read(cacheFile, &c)
	if errors.Is(err, fs.ErrNotExist) {
		err = nil
	}
	return c, err
}

// SaveCache writes the cache.
func (s Store) SaveCache(c Cache) error { return s.write(cacheFile, c) }

// ClearCache removes the cache, after a logout or a change of server.
func (s Store) ClearCache() error {
	err := os.Remove(filepath.Join(s.Dir, cacheFile))
	if errors.Is(err, fs.ErrNotExist) {
		return nil
	}
	return err
}

func (s Store) read(name string, v any) error {
	b, err := os.ReadFile(filepath.Join(s.Dir, name))
	if err != nil {
		return err
	}
	return json.Unmarshal(b, v)
}

// write puts v in name through a temporary file beside it, synced before and after the rename.
func (s Store) write(name string, v any) error {
	b, err := json.Marshal(v)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(s.Dir, 0o700); err != nil {
		return err
	}
	f, err := os.CreateTemp(s.Dir, name+".*.part")
	if err != nil {
		return err
	}
	tmp := f.Name()
	defer os.Remove(tmp) // gone after a successful rename; cleans up otherwise
	if _, err := f.Write(b); err != nil {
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
	if err := os.Rename(tmp, filepath.Join(s.Dir, name)); err != nil {
		return err
	}
	if d, err := os.Open(s.Dir); err == nil {
		_ = d.Sync()
		d.Close()
	}
	return nil
}

func newID() string {
	b := make([]byte, 16)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}
