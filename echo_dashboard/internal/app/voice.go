package app

import (
	"context"
	"errors"
	"log"
	"net/http"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/api"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/auth"
)

// voiceRetry is how long after a failed request (other than voice being off) the app asks again.
const voiceRetry = time.Minute

// voiceState keeps the device's voice login in the auth file (REQ-ECH-040). Everything runs on the loop;
// the request itself runs in the background.
type voiceState struct {
	writer  *auth.Writer
	on      bool      // protocol 3 or later, with a share directory
	busy    bool      // a request is out
	gen     int       // raised when the login changes, so an answer for the old one is dropped
	renewAt time.Time // when to ask for a new token; zero: there is none
	expires time.Time // when the token in the file stops working; zero: no file
	timer   *time.Timer
}

func (a *App) initVoice() {
	v := &a.voice
	v.writer = &auth.Writer{Dir: a.opt.Env.Share}
	v.on = a.opt.Env.Protocol >= 3 && a.opt.Env.Share != ""
	if v.on && !a.loggedIn() {
		a.removeVoiceFile()
	}
}

// refreshVoice asks for a voice token when there is none or the current one is past half its life.
func (a *App) refreshVoice() {
	v := &a.voice
	if !v.on || v.busy {
		return
	}
	if !a.loggedIn() {
		a.clearVoice()
		return
	}
	if !v.renewAt.IsZero() && a.now().Before(v.renewAt) {
		return
	}
	v.busy = true
	gen := v.gen
	a.background(func() func() {
		ctx, cancel := context.WithTimeout(a.ctx, 30*time.Second)
		login, err := a.client.VoiceToken(ctx)
		cancel()
		return func() { a.voiceAnswered(gen, login, err) }
	})
}

func (a *App) voiceAnswered(gen int, login api.VoiceLogin, err error) {
	v := &a.voice
	v.busy = false
	if gen != v.gen || !a.loggedIn() {
		return // logged out or in again meanwhile
	}
	var status *api.StatusError
	if errors.As(err, &status) && status.Code == http.StatusServiceUnavailable {
		// Voice is off at the server: no file; asked again at the next sync.
		v.renewAt = time.Time{}
		a.removeVoiceFile()
		return
	}
	now := a.now()
	expires, perr := time.Parse(time.RFC3339, login.ExpiresAt)
	if err == nil && (perr != nil || login.Token == "" || login.URL == "" || !expires.After(now)) {
		err = errors.New("unusable voice token answer")
	}
	if err != nil {
		log.Printf("app: voice token: %v", err)
		a.scheduleVoice(voiceRetry) // the current file, if any, stays until its token expires
		if !v.expires.IsZero() && !now.Before(v.expires) {
			a.removeVoiceFile()
		}
		return
	}
	if err := v.writer.Write(auth.Voice{URL: login.URL, Token: login.Token, ExpiresAt: login.ExpiresAt}); err != nil {
		log.Printf("app: writing the auth file: %v", err)
		a.scheduleVoice(voiceRetry)
		return
	}
	v.renewAt, v.expires = now.Add(expires.Sub(now)/2), expires
	a.scheduleVoice(expires.Sub(now) / 2)
}

// scheduleVoice asks again after d, besides the asks after each sync.
func (a *App) scheduleVoice(d time.Duration) {
	v := &a.voice
	if v.timer != nil {
		v.timer.Stop()
	}
	gen := v.gen
	v.timer = time.AfterFunc(d, func() {
		a.post(func() {
			if gen == a.voice.gen {
				a.voice.renewAt = time.Time{}
				a.refreshVoice()
			}
		})
	})
}

// clearVoice forgets the voice login and removes the file: logged out or another server.
func (a *App) clearVoice() {
	v := &a.voice
	if !v.on {
		return
	}
	v.gen++
	v.renewAt = time.Time{}
	if v.timer != nil {
		v.timer.Stop()
		v.timer = nil
	}
	a.removeVoiceFile()
}

func (a *App) removeVoiceFile() {
	a.voice.expires = time.Time{}
	if err := a.voice.writer.Remove(); err != nil {
		log.Printf("app: removing the auth file: %v", err)
	}
}
