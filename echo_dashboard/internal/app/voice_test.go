package app

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/auth"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/fakeserver"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/store"
)

// protocol3 starts the app as a protocol 3 device does: with a share directory.
func protocol3(dir *string) func(*Options) {
	share := withShare(dir)
	return func(o *Options) {
		share(o)
		o.Env.Protocol = 3
	}
}

func readAuth(t *testing.T, path string) (map[string]any, os.FileMode, bool) {
	t.Helper()
	info, err := os.Stat(path)
	if err != nil {
		return nil, 0, false
	}
	b, err := os.ReadFile(path)
	if err != nil {
		return nil, 0, false
	}
	var m map[string]any
	if json.Unmarshal(b, &m) != nil {
		return nil, 0, false
	}
	return m, info.Mode().Perm(), true
}

func voiceToken(m map[string]any) string {
	v, _ := m["voice"].(map[string]any)
	s, _ := v["token"].(string)
	return s
}

func gone(path string) func() bool {
	return func() bool { _, err := os.Stat(path); return os.IsNotExist(err) }
}

func loggedIn(srv *fakeserver.Server) *store.Settings {
	return &store.Settings{ServerURL: srv.URL, Token: "tok", LoggedInAs: "Ouder", DeviceID: "d"}
}

// VER-ECH-040 (REQ-ECH-040): under protocol 3 the app writes auth.json, mode 0600, with only the voice
// login and not the app's own token.
func TestVoiceAuthWritten(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	srv.Set(func(s *fakeserver.Server) { s.Voice = true })
	var share string
	r := start(t, loggedIn(srv), protocol3(&share))
	path := filepath.Join(share, auth.FileName)
	r.eventually(t, "auth file written", func() bool { _, _, ok := readAuth(t, path); return ok })
	m, mode, _ := readAuth(t, path)
	if mode != 0o600 {
		t.Errorf("mode %o", mode)
	}
	if len(m) != 3 || m["format"] != float64(1) || m["app"] != "Buddyplan" {
		t.Errorf("file %v", m)
	}
	v := m["voice"].(map[string]any)
	if len(v) != 3 || v["url"] != "wss://planner.example/api/voice/realtime" || v["token"] != "bpv_voice-1" {
		t.Errorf("voice %v", v)
	}
	if _, err := time.Parse(time.RFC3339, v["expires_at"].(string)); err != nil {
		t.Errorf("expires_at %v", v["expires_at"])
	}
	b, _ := os.ReadFile(path)
	if strings.Contains(string(b), `"tok"`) || strings.Contains(string(b), srv.URL) {
		t.Error("the app's own token or server address is in the file")
	}
	entries, _ := os.ReadDir(share)
	for _, e := range entries {
		if strings.HasSuffix(e.Name(), ".part") {
			t.Errorf("left behind: %s", e.Name())
		}
	}
}

// VER-ECH-040 (REQ-ECH-040): a new token is fetched and written after half the lifetime.
func TestVoiceAuthRenewed(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	srv.Set(func(s *fakeserver.Server) { s.Voice, s.VoiceLife = true, 2*time.Second })
	var share string
	r := start(t, loggedIn(srv), protocol3(&share))
	path := filepath.Join(share, auth.FileName)
	r.eventually(t, "first token", func() bool { m, _, ok := readAuth(t, path); return ok && voiceToken(m) == "bpv_voice-1" })
	started := time.Now()
	r.eventually(t, "renewed", func() bool { m, _, ok := readAuth(t, path); return ok && voiceToken(m) == "bpv_voice-2" })
	if d := time.Since(started); d < 500*time.Millisecond {
		t.Errorf("renewed after %v, before half the lifetime", d)
	}
}

// VER-ECH-040 (REQ-ECH-040): the file goes while voice is not available, and comes back at a later sync;
// it goes after a logout and after a login to another server.
func TestVoiceAuthRemoved(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	srv.Set(func(s *fakeserver.Server) { s.Voice = true })
	var share string
	r := start(t, loggedIn(srv), protocol3(&share))
	path := filepath.Join(share, auth.FileName)
	written := func() bool { _, _, ok := readAuth(t, path); return ok }
	r.eventually(t, "written", written)

	// voice switched off at the server
	srv.Set(func(s *fakeserver.Server) { s.Voice = false })
	r.onLoop(func() { r.app.voice.renewAt = time.Time{}; r.app.refreshVoice() })
	r.eventually(t, "removed while voice is off", gone(path))
	srv.Set(func(s *fakeserver.Server) { s.Voice = true })
	r.onLoop(r.app.refresh)
	r.eventually(t, "back at the next sync", written)

	// logged out: the server refuses the app's token
	srv.Set(func(s *fakeserver.Server) { s.Token = "other" })
	r.onLoop(r.app.refresh)
	r.eventually(t, "removed after logout", gone(path))

	// a login to another server
	srv.Set(func(s *fakeserver.Server) { s.Token = "tok" })
	r.onLoop(func() {
		r.app.settings.Token = "tok"
		r.app.creds.Store(&credentials{url: srv.URL, token: "tok"})
		r.app.startSync(r.app.ctx)
	})
	r.eventually(t, "written again", written)
	other := fakeserver.New("tok2")
	defer other.Close()
	r.onLoop(func() { r.app.clearVoice() }) // what login does once the new server took the password
	r.eventually(t, "removed after a change of server", gone(path))
}

// VER-ECH-040 (REQ-ECH-040): under protocol 2 there is no auth file and no voice token is asked.
func TestNoVoiceAuthBeforeProtocol3(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	srv.Set(func(s *fakeserver.Server) { s.Voice = true })
	var share string
	r := start(t, loggedIn(srv), withShare(&share), func(o *Options) { o.Env.Protocol = 2 })
	r.eventually(t, "synced", func() bool { return r.app.hasData })
	r.eventually(t, "glance written", func() bool { _, ok := readGlance(filepath.Join(share, "glance.json")); return ok })
	if _, err := os.Stat(filepath.Join(share, auth.FileName)); !os.IsNotExist(err) {
		t.Error("auth file under protocol 2")
	}
	if n := srv.Count("/api/app/voice-token"); n != 0 {
		t.Errorf("%d voice token requests", n)
	}
}
