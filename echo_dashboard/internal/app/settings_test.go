package app

import (
	"encoding/json"
	"fmt"
	"image"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/fakeserver"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/host"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/store"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/ui"
)

var darkBackground = ui.Dark.Background

// typeInto taps a field, checks the keyboard request, types s and finishes with Enter and done.
func (d *device) typeInto(r *running, id, label, kind, s string) {
	d.t.Helper()
	d.tap(r.hit(d.t, id))
	for {
		m := d.next()
		if m.kind != 5 {
			continue
		}
		var f host.Field
		if err := json.Unmarshal(m.payload, &f); err != nil || !f.Up || f.Label != label || f.Kind != kind {
			d.t.Fatalf("%s: keyboard request %s", id, m.payload)
		}
		if kind == "password" && f.Value != "" {
			d.t.Fatalf("password sent to the keyboard: %q", f.Value)
		}
		break
	}
	// Clear what is there, then type.
	for range 40 {
		d.send(host.Event{T: "key", K: "Backspace"})
	}
	d.send(host.Event{T: "text", S: s})
	d.send(host.Event{T: "key", K: "Enter"})
	d.send(host.Event{T: "key", K: "done"})
}

func (r *running) settingsOnDisk(t *testing.T) store.Settings {
	t.Helper()
	st, err := (store.Store{Dir: r.data}).LoadSettings()
	if err != nil {
		t.Fatal(err)
	}
	return st
}

func (r *running) feedback() string {
	var s string
	r.onLoop(func() { s = r.app.set.feedback })
	return s
}

// VER-ECH-115, VER-ECH-114 (REQ-DSH-015, REQ-DSH-014, REQ-ECH-013, REQ-ECH-016): without a login the
// settings open on 'Connectie'; logging in with typed fields keeps the URL without '/', the token and
// the name, empties the fields, and starts syncing.
func TestFirstLogin(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	srv.Tasks = []data.CachedTask{}
	r := start(t, nil)
	d := dial(t, r.socket, show8)
	d.next()
	r.eventually(t, "settings open on Connectie", func() bool { return r.app.view == viewSettings && r.app.set.tab == tabConnectie })

	d.tap(r.hit(t, "login"))
	r.eventually(t, "fields required", func() bool { return r.app.set.feedback == msgFieldsRequired })

	d.typeInto(r, "field:url", "Server URL", "url", srv.URL+"/")
	d.typeInto(r, "field:user", "Gebruikersnaam", "text", "ouder")
	d.typeInto(r, "field:pass", "Wachtwoord", "password", "geheim")
	r.eventually(t, "fields typed", func() bool { return r.app.set.pass.Value == "geheim" })
	d.tap(r.hit(t, "login"))
	r.eventually(t, "logged in", func() bool { return r.app.set.feedback == msgLoggedIn })

	st := r.settingsOnDisk(t)
	if st.ServerURL != srv.URL || st.Token != "tok" || st.LoggedInAs != "Ouder" {
		t.Errorf("settings %+v", st)
	}
	r.onLoop(func() {
		if r.app.set.user.Value != "" || r.app.set.pass.Value != "" {
			t.Errorf("fields not emptied: %q %q", r.app.set.user.Value, r.app.set.pass.Value)
		}
	})
	srv.Set(func(s *fakeserver.Server) {
		l := s.Logins[len(s.Logins)-1]
		if l["device_type"] != "dashboard" || l["device_name"] != "Echo Show 8 (Keuken)" || l["device_id"] != st.DeviceID || l["authorization"] != "" {
			t.Errorf("login request %v", l)
		}
	})
	r.eventually(t, "synced", func() bool { return r.app.hasData })
}

// VER-ECH-115 (REQ-DSH-015): a failed login keeps the previous URL, login and cache.
func TestFailedLoginKeepsEverything(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	old := store.Settings{ServerURL: srv.URL, Token: "tok", LoggedInAs: "Ouder", DeviceID: "d"}
	r := start(t, &old)
	r.eventually(t, "synced", func() bool { return r.app.hasData })
	d := dial(t, r.socket, show8)
	d.next()
	d.tap(r.hit(t, "settings"))
	d.typeInto(r, "field:url", "Server URL", "url", "http://127.0.0.1:1")
	d.typeInto(r, "field:user", "Gebruikersnaam", "text", "ouder")
	d.typeInto(r, "field:pass", "Wachtwoord", "password", "fout")
	r.eventually(t, "fields typed", func() bool { return r.app.set.pass.Value == "fout" })
	d.tap(r.hit(t, "login"))
	r.eventually(t, "login failed", func() bool { return r.app.set.feedback == msgLoginFailed })

	if st := r.settingsOnDisk(t); st.ServerURL != srv.URL || st.Token != "tok" {
		t.Errorf("settings changed: %+v", st)
	}
	if _, err := os.Stat(filepath.Join(r.data, "cache.json")); err != nil {
		t.Errorf("cache gone: %v", err)
	}
	r.onLoop(func() {
		if !r.app.hasData {
			t.Error("data gone")
		}
	})
}

// VER-ECH-116 (REQ-DSH-016): the persons, with a switch each, on by default, kept in the settings.
func TestPersonsTab(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	srv.Users = []map[string]any{
		{"id": 4, "name": "Kind", "profile_color": "#3498db"},
		{"id": 5, "name": "Ouder", "profile_color": nil},
	}
	r := start(t, &store.Settings{ServerURL: srv.URL, Token: "tok", LoggedInAs: "Ouder", DeviceID: "d"})
	d := dial(t, r.socket, show8)
	d.next()
	d.tap(r.hit(t, "settings"))
	d.tap(r.hit(t, "tab:Taken"))
	r.eventually(t, "persons loaded", func() bool { return r.app.set.usersState == usersLoaded })
	if st := r.settingsOnDisk(t); !st.UserEnabled[4] || !st.UserEnabled[5] || st.UserColors[4] != "blauw" {
		t.Errorf("settings %+v", st)
	}
	d.tap(r.hit(t, "user:4"))
	r.eventually(t, "Kind hidden", func() bool { return !r.app.settings.UserEnabled[4] })
	if st := r.settingsOnDisk(t); st.UserEnabled[4] {
		t.Error("switch not saved")
	}

	srv.Set(func(s *fakeserver.Server) { s.Status["/api/app/users"] = 500 })
	d.tap(r.hit(t, "tab:Systeem"))
	d.tap(r.hit(t, "tab:Taken"))
	r.eventually(t, "fetch failed", func() bool { return r.app.set.usersState == usersFailed })
}

// VER-ECH-014, VER-ECH-111 (REQ-ECH-014, REQ-DSH-011): the PIN is chosen on the keypad and asked from
// then on; turning the protection off removes it.
func TestChoosingAPin(t *testing.T) {
	r := start(t, &store.Settings{ServerURL: "http://127.0.0.1:1", Token: "tok", LoggedInAs: "Ouder", DeviceID: "d"})
	d := dial(t, r.socket, show8)
	d.next()
	d.tap(r.hit(t, "settings"))
	d.tap(r.hit(t, "tab:Beveiliging"))
	d.tap(r.hit(t, "pin-toggle"))
	d.tap(r.hit(t, "pin-choose"))
	for _, k := range "2468" {
		d.tap(r.hit(t, "pin:"+string(k)))
	}
	r.eventually(t, "PIN saved", func() bool { return r.app.set.pinFeedback == msgPinSaved && r.app.pin == nil })
	if st := r.settingsOnDisk(t); !st.PinEnabled || st.Pin != "2468" {
		t.Errorf("settings %+v", st)
	}

	d.tap(r.hit(t, "close"))
	d.tap(r.hit(t, "settings"))
	r.hit(t, "pin:2") // asked now
	r.onLoop(func() { r.app.pin = nil })

	r.onLoop(func() { r.app.showSettings(tabBeveiliging) })
	d.tap(r.hit(t, "pin-toggle"))
	r.eventually(t, "protection off", func() bool { return !r.app.settings.PinEnabled })
	if st := r.settingsOnDisk(t); st.PinEnabled || st.Pin != "" {
		t.Errorf("settings %+v", st)
	}
}

// VER-ECH-141 (REQ-DSH-041): 'Donkere modus' switches the theme at once and is kept.
func TestDarkMode(t *testing.T) {
	r := start(t, nil)
	d := dial(t, r.socket, show8)
	d.next()
	d.tap(r.hit(t, "tab:Systeem"))
	d.tap(r.hit(t, "dark"))
	r.eventually(t, "dark", func() bool {
		return r.app.settings.DarkMode && r.app.shown != nil && r.app.shown.RGBAAt(600, 790) == darkBackground
	})
	if !r.settingsOnDisk(t).DarkMode {
		t.Error("not saved")
	}
}

// VER-ECH-019 (REQ-ECH-019): thirty persons on 'Taken' are shown a page at a time, four on the Echo
// Show 5, and a swipe over them moves through the pages.
func TestPersonsInPages(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	for i := range 30 {
		srv.Users = append(srv.Users, map[string]any{"id": 100 + i, "name": fmt.Sprintf("Persoon %d", i), "profile_color": nil})
	}
	r := start(t, &store.Settings{ServerURL: srv.URL, Token: "tok", LoggedInAs: "Ouder", DeviceID: "d"})
	d := dial(t, r.socket, show5)
	d.next()
	d.tap(r.hit(t, "settings"))
	d.tap(r.hit(t, "tab:Taken"))
	r.eventually(t, "persons loaded", func() bool { return r.app.set.usersState == usersLoaded })
	onScreen := func() []string {
		var ids []string
		r.onLoop(func() {
			for _, h := range r.app.Frame(Show5.X, Show5.Y).Hits {
				if strings.HasPrefix(h.ID, "user:") {
					ids = append(ids, h.ID)
				}
			}
		})
		return ids
	}
	if got := onScreen(); len(got) != 4 || got[0] != "user:100" {
		t.Fatalf("first page %v", got)
	}
	d.swipe(image.Pt(480, 300), image.Pt(480, 200))
	r.eventually(t, "second page", func() bool { return r.app.set.usersPage == 1 })
	if got := onScreen(); len(got) != 4 || got[0] != "user:104" {
		t.Errorf("second page %v", got)
	}
	d.tap(r.hit(t, "user:105"))
	r.eventually(t, "a person on the second page switched", func() bool { return !r.app.settings.UserEnabled[105] })
	for range 6 { // exactly to the last page: with more, swipes still on their way would pass the check
		d.swipe(image.Pt(480, 300), image.Pt(480, 200))
	}
	r.eventually(t, "last page", func() bool { return r.app.set.usersPage == 7 })
	if got := onScreen(); len(got) != 2 || got[0] != "user:128" {
		t.Errorf("last page %v", got)
	}
	d.swipe(image.Pt(480, 200), image.Pt(480, 300))
	r.eventually(t, "back a page", func() bool { return r.app.set.usersPage == 6 })
}

// VER-ECH-016 (REQ-ECH-016): an Echo Show 5 logs in as 'Echo Show 5 (<device name>)'.
func TestShow5DeviceName(t *testing.T) {
	r := start(t, nil)
	d := dial(t, r.socket, show5)
	d.next()
	var name string
	r.onLoop(func() { name = r.app.deviceName() })
	if name != "Echo Show 5 (Slaapkamer)" {
		t.Errorf("device name %q", name)
	}
}
