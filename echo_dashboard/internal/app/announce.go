package app

import (
	"context"
	"errors"
	"log"
	"strconv"
	"strings"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/announce"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/api"
)

// announceState has the device say the server's 'now', reminders and 'Lukt het?' through announcement
// files (REQ-ECH-070, protocol 7), and reports back what became of them (REQ-BE-188). The app's own
// sounds (a timer step that is up, done) go the same way.
type announceState struct {
	writer *announce.Writer
	on     bool // protocol 7 or later, with a share directory
	busy   bool
	gen    int
	local  int // numbers the app's own announcements
}

const (
	serverPrefix = "bp-"  // announcements of the server: bp-<id>
	localPrefix  = "app-" // the app's own sounds
	maxSpeech    = announce.MaxSpeech
)

func (a *App) initAnnouncements() {
	s := &a.annc
	s.writer = &announce.Writer{Dir: a.opt.Env.Share}
	s.on = a.opt.Env.Protocol >= 7 && a.opt.Env.Share != ""
	if s.on && !a.loggedIn() {
		_ = s.writer.Clear()
	}
}

// clearAnnouncements drops what waits for the last login.
func (a *App) clearAnnouncements() {
	a.annc.gen++
	if a.annc.on {
		if err := a.annc.writer.Clear(); err != nil {
			log.Printf("app: clearing announcements: %v", err)
		}
	}
}

// announcePersons are the persons this device shows, whose announcements it plays.
func (a *App) announcePersons() []int {
	var ids []int
	for _, p := range a.guidPersons() {
		ids = append(ids, p.PersonID)
	}
	return ids
}

// refreshAnnouncements reports results and fetches new announcements; called with the guidance poll.
func (a *App) refreshAnnouncements() {
	s := &a.annc
	if !s.on || s.busy || !a.loggedIn() || !a.guid.has {
		return
	}
	persons := a.announcePersons()
	s.busy = true
	device, w := a.settings.DeviceID, s.writer
	a.background(func() func() {
		ctx, cancel := context.WithTimeout(a.ctx, 60*time.Second)
		defer cancel()
		results, err := w.Results()
		if err != nil {
			log.Printf("app: announcement results: %v", err)
		}
		for _, r := range results {
			id, ok := strings.CutPrefix(r.ID, serverPrefix)
			n, err := strconv.Atoi(id)
			if !ok || err != nil {
				continue // the app's own sounds
			}
			if err := a.client.AnnouncementResult(ctx, n, device, r.Status, r.Reason); err != nil {
				log.Printf("app: reporting announcement %d: %v", n, err)
			}
		}
		if len(persons) == 0 {
			return func() { s.busy = false }
		}
		got, err := a.client.Announcements(ctx, device, persons)
		if err != nil {
			log.Printf("app: announcements: %v", err)
			return func() { s.busy = false }
		}
		for _, an := range got {
			a.putAnnouncement(ctx, w, device, an)
		}
		return func() { s.busy = false }
	})
}

// putAnnouncement writes one of the server's announcements, with its speech when there is any. One the
// device cannot take now is reported dropped at once, so the server moves on.
// It runs off the loop, so it uses only what it is given and the client.
func (a *App) putAnnouncement(ctx context.Context, w *announce.Writer, device string, an api.Announcement) {
	item := announce.Announcement{
		ID:       serverPrefix + strconv.Itoa(an.ID),
		Sound:    an.Sound,
		Page:     true,
		Priority: an.Priority,
	}
	if t, err := time.Parse(time.RFC3339, an.ExpiresAt); err == nil {
		item.ExpiresAt = t
	}
	if an.SpeechURL != "" {
		b, err := a.client.Fetch(ctx, an.SpeechURL, maxSpeech)
		if err != nil {
			log.Printf("app: speech of announcement %d: %v", an.ID, err) // the sound alone, then
		} else {
			item.Speech = b
		}
	}
	err := w.Put(item)
	if errors.Is(err, announce.ErrFull) {
		_ = a.client.AnnouncementResult(ctx, an.ID, device, announce.StatusDropped, "queue_full")
		return
	}
	if err != nil {
		log.Printf("app: announcement %d: %v", an.ID, err)
		_ = a.client.AnnouncementResult(ctx, an.ID, device, announce.StatusRefused, "app")
	}
}

// speakStep has the device read a step out as it is shown, quietly (REQ-ECH-070).
func (a *App) speakStep(st api.Step) {
	s := &a.annc
	if !s.on {
		return
	}
	s.local++
	item := announce.Announcement{
		ID:        localPrefix + "step-" + strconv.Itoa(st.ID) + "-" + strconv.Itoa(s.local),
		Priority:  announce.PriorityLow,
		ExpiresAt: a.now().Add(time.Minute),
	}
	w := s.writer
	a.background(func() func() {
		ctx, cancel := context.WithTimeout(a.ctx, 30*time.Second)
		defer cancel()
		b, err := a.client.Fetch(ctx, "api/app/steps/"+strconv.Itoa(st.ID)+"/speech.wav", maxSpeech)
		if err != nil {
			log.Printf("app: speech of step %d: %v", st.ID, err)
			return nil
		}
		item.Speech = b
		if err := w.Put(item); err != nil && !errors.Is(err, announce.ErrFull) {
			log.Printf("app: step %d: %v", st.ID, err)
		}
		return nil
	})
}

// playSound has the device play one of its own sounds, quietly ('low'): a timer step that is up, a
// task done (REQ-DSH-061, REQ-DSH-063).
func (a *App) playSound(sound string) {
	s := &a.annc
	if !s.on {
		return
	}
	s.local++
	id := localPrefix + strconv.FormatInt(a.now().Unix(), 36) + "-" + strconv.Itoa(s.local)
	item := announce.Announcement{ID: id, Sound: sound, Priority: announce.PriorityLow, ExpiresAt: a.now().Add(time.Minute)}
	w := s.writer
	a.background(func() func() {
		if err := w.Put(item); err != nil && !errors.Is(err, announce.ErrFull) {
			log.Printf("app: sound %s: %v", sound, err)
		}
		return nil
	})
}
