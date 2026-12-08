// Package auth writes the auth file: the logins the app shares with the device for services of its own
// server (REQ-ECH-040, PROTOCOL.md "The auth file", format 1). The one service now is voice.
//
// The file is a contract with the TECHO5 OS. A change to what lands in it must be reported to the OS
// side (echo_dashboard/CLAUDE.md).
package auth

import (
	"encoding/json"
	"errors"
	"io/fs"
	"os"
	"path/filepath"
)

const (
	// Format is the auth format written.
	Format = 1
	// FileName is the file in the share directory.
	FileName = "auth.json"
	// MaxSize is the largest file the device reads.
	MaxSize = 16 << 10
)

// File is the auth file. It holds only the voice login: never the app's own token or settings.
type File struct {
	Format int    `json:"format"`
	App    string `json:"app"`
	Voice  *Voice `json:"voice"`
}

// Voice is the login for the device's voice assistant.
type Voice struct {
	URL       string `json:"url"`
	Token     string `json:"token"`
	ExpiresAt string `json:"expires_at"`
}

// Writer writes the file in Dir (TECHO5_APP_SHARE); with Dir "" it does nothing.
type Writer struct {
	Dir string
}

func (w *Writer) path() string { return filepath.Join(w.Dir, FileName) }

// Write puts the voice login in place: written beside it with mode 0600, then renamed.
func (w *Writer) Write(v Voice) error {
	if w.Dir == "" {
		return nil
	}
	b, err := json.MarshalIndent(File{Format: Format, App: "Buddyplan", Voice: &v}, "", "  ")
	if err != nil {
		return err
	}
	if len(b) > MaxSize {
		return errors.New("auth: file too large")
	}
	f, err := os.CreateTemp(w.Dir, FileName+".*.part")
	if err != nil {
		return err
	}
	tmp := f.Name()
	defer os.Remove(tmp) // gone after the rename; cleans up otherwise
	if err := f.Chmod(0o600); err != nil {
		f.Close()
		return err
	}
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
	if err := os.Rename(tmp, w.path()); err != nil {
		return err
	}
	if d, err := os.Open(w.Dir); err == nil {
		_ = d.Sync()
		d.Close()
	}
	return nil
}

// Remove takes the file away; a missing file is fine.
func (w *Writer) Remove() error {
	if w.Dir == "" {
		return nil
	}
	if err := os.Remove(w.path()); err != nil && !errors.Is(err, fs.ErrNotExist) {
		return err
	}
	return nil
}
