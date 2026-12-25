package app

import (
	"log"
	"maps"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/glance"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/palette"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/syncer"
)

// glanceState keeps the glance file (REQ-ECH-021) up to date. One write runs at a time, off the loop;
// a request during a write is done after it, with the state of that moment.
type glanceState struct {
	writer  *glance.Writer
	busy    bool
	pending bool
	lastOK  time.Time // the last sync that reached the server
}

// publishGlance writes the glance file, or removes it while there is nothing to show. It runs on the
// loop; the writer skips a write that changes nothing (glance.Writer.Update).
func (a *App) publishGlance() {
	g := &a.glance
	if g.writer == nil || g.writer.Dir == "" {
		return
	}
	if g.busy {
		g.pending = true
		return
	}
	g.busy, g.pending = true, false

	loggedIn := a.loggedIn()
	enabled := maps.Clone(a.settings.UserEnabled)
	colors := maps.Clone(a.settings.UserColors)
	offline := a.syncState == syncer.Offline
	lastOK := g.lastOK
	today := data.Today(a.now())

	a.background(func() func() {
		bundle, synced := a.repo.Snapshot()
		if !loggedIn || len(bundle.Weeks) == 0 {
			if err := g.writer.Remove(); err != nil {
				log.Printf("app: removing the glance file: %v", err)
			}
			return a.glanceDone
		}
		if lastOK.After(synced) {
			synced = lastOK
		}
		f := glance.Build(glance.Input{
			Bundle:  bundle,
			Today:   today,
			Synced:  synced,
			Offline: offline,
			Shown: func(id int) bool {
				on, ok := enabled[id]
				return !ok || on // hidden only when switched off (REQ-DSH-016)
			},
			TaskLabel: func(t data.CachedTask) string { return taskLabel(t, colors) },
		})
		if _, err := g.writer.Update(f); err != nil {
			log.Printf("app: writing the glance file: %v", err)
		}
		return a.glanceDone
	})
}

func (a *App) glanceDone() {
	a.glance.busy = false
	if a.glance.pending {
		a.publishGlance()
	}
}

// glanceSynced notes a sync's outcome for the glance file.
func (a *App) glanceSynced(st syncer.State) {
	switch st {
	case syncer.Connected:
		a.glance.lastOK = a.now()
		a.refreshVoice()    // REQ-ECH-040
		a.refreshAccess()   // REQ-ECH-060
		a.autoCheckUpdate() // REQ-DSH-050: at start and every hour
	case syncer.Syncing:
		return
	}
	a.publishGlance()
}

// taskLabel is the colour label of a task's person, as on the dashboard (personLabel).
func taskLabel(t data.CachedTask, colors map[int]string) string {
	return labelOf(t.ProfileColor, t.PersonID, colors)
}

// labelOf is the colour label of a task's person: the task's own, else the one the settings know.
func labelOf(profileColor string, personID *int, colors map[int]string) string {
	if profileColor != "" {
		return palette.MigrateStoredColor(profileColor)
	}
	if personID != nil {
		if c := colors[*personID]; c != "" {
			return palette.MigrateStoredColor(c)
		}
	}
	return ""
}
