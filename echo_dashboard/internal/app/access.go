package app

import (
	"context"
	"log"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/access"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/api"
)

// accessState carries the server's SSH setting for this device to the OS in the access file
// (REQ-ECH-060). Everything runs on the loop; the request itself runs in the background.
type accessState struct {
	writer   *access.Writer
	on       bool   // protocol 5 or later, with a share directory: the OS can apply the file
	busy     bool   // a request is out
	gen      int    // raised when the login changes, so an answer for the old one is dropped
	revision string // the revision in the file; "" when there is none
}

func (a *App) initAccess() {
	s := &a.access
	s.writer = &access.Writer{Dir: a.opt.Env.Share}
	s.on = a.opt.Env.Protocol >= 5 && a.opt.Env.Share != ""
	if s.on && !a.loggedIn() {
		a.removeAccessFile()
	}
}

// refreshAccess asks for the device's access setting; called after every sync.
func (a *App) refreshAccess() {
	s := &a.access
	if s.busy || !a.loggedIn() {
		return
	}
	s.busy = true
	gen, canApply := s.gen, s.on
	a.background(func() func() {
		ctx, cancel := context.WithTimeout(a.ctx, 30*time.Second)
		got, err := a.client.DeviceAccess(ctx, canApply)
		cancel()
		return func() { a.accessAnswered(gen, got, err) }
	})
}

func (a *App) accessAnswered(gen int, got api.DeviceAccess, err error) {
	s := &a.access
	s.busy = false
	if gen != s.gen || !a.loggedIn() || !s.on {
		return
	}
	if err != nil {
		log.Printf("app: device access: %v", err) // the file stays as it is
		return
	}
	if got.Revision == "" || got.Revision == s.revision {
		return
	}
	keys, left := access.Clean(got.SSH.AuthorizedKeys)
	for _, l := range left {
		log.Printf("app: device access: key left out: %.40q", l)
	}
	f := access.File{Revision: got.Revision, SSH: access.SSH{Enabled: got.SSH.Enabled, AuthorizedKeys: keys}}
	if err := s.writer.Write(f); err != nil {
		log.Printf("app: writing the access file: %v", err)
		return
	}
	s.revision = got.Revision
	log.Printf("app: access file revision %s: SSH %v, %d keys", got.Revision, f.SSH.Enabled, len(keys))
}

// clearAccess removes the file: logged out or another server. The OS then stops SSH and gives the
// device's own switch back.
func (a *App) clearAccess() {
	a.access.gen++
	if a.access.on {
		a.removeAccessFile()
	}
}

func (a *App) removeAccessFile() {
	a.access.revision = ""
	if err := a.access.writer.Remove(); err != nil {
		log.Printf("app: removing the access file: %v", err)
	}
}
