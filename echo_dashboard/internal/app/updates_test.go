package app

import (
	"bytes"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/fakeserver"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/store"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/update"
)

// publish puts release version with program in the fake GitHub release, signed with priv, and has the
// server run it.
func publish(srv *fakeserver.Server, priv ed25519.PrivateKey, version string, program []byte) {
	sum := sha256.Sum256(program)
	m := update.Manifest{Format: 1, Version: version, Echo: update.File{
		URL: srv.URL + "/releases/v" + version + "/buddyplan-echo-" + version, Size: int64(len(program)), SHA256: hex.EncodeToString(sum[:]),
	}}
	body, _ := json.Marshal(m)
	srv.Set(func(s *fakeserver.Server) {
		if s.ReleaseFiles == nil {
			s.ReleaseFiles = map[string][]byte{}
		}
		s.Release = version
		s.ReleaseFiles["/v"+version+"/manifest.json"] = body
		s.ReleaseFiles["/v"+version+"/manifest.json.sig"] = []byte(base64.StdEncoding.EncodeToString(ed25519.Sign(priv, body)))
		s.ReleaseFiles["/v"+version+"/buddyplan-echo-"+version] = program
	})
}

// updatesApp is an app at version 1.0.0, logged in to srv, on the tab 'Updates'.
func updatesApp(t *testing.T, srv *fakeserver.Server, pub ed25519.PublicKey, rolledBack string) (*running, *device, string) {
	t.Helper()
	newPath := filepath.Join(t.TempDir(), "app.new")
	r := start(t, &store.Settings{ServerURL: srv.URL, Token: "tok", LoggedInAs: "Ouder", DeviceID: "d"}, func(o *Options) {
		o.Version, o.ReleaseKey, o.Env.New, o.Env.RolledBack = "1.0.0", pub, newPath, rolledBack
		o.ReleasesURL = srv.URL + "/releases"
	})
	d := dial(t, r.socket, show8)
	d.next()
	d.tap(r.hit(t, "settings"))
	d.tap(r.hit(t, "tab:Updates"))
	return r, d, newPath
}

// VER-ECH-030, VER-ECH-150 (REQ-ECH-030, REQ-DSH-050): a dev server and a release without files are
// told; a newer version of the server's release is offered; 'Later' changes nothing; 'Installeren' puts the checked program at TECHO5_APP_NEW and stops the
// app with ErrRestart (exit code 75).
func TestUpdateFromTheSettings(t *testing.T) {
	pub, priv, _ := ed25519.GenerateKey(rand.Reader)
	srv := fakeserver.New("tok")
	defer srv.Close()
	r, d, newPath := updatesApp(t, srv, pub, "")

	d.tap(r.hit(t, "update-check"))
	r.eventually(t, "dev server", func() bool { return r.app.upd.status == msgNoServerVersion })

	srv.Set(func(s *fakeserver.Server) { s.Release = "1.1.0" })
	d.tap(r.hit(t, "update-check"))
	r.eventually(t, "no files", func() bool { return r.app.upd.status == "Er staat geen update klaar voor versie 1.1.0." })

	publish(srv, priv, "1.0.0", []byte("same"))
	d.tap(r.hit(t, "update-check"))
	r.eventually(t, "latest", func() bool { return r.app.upd.status == msgLatest })

	program := bytes.Repeat([]byte("new program "), 1000)
	publish(srv, priv, "1.1.0", program)
	d.tap(r.hit(t, "update-check"))
	r.eventually(t, "offered", func() bool { return r.app.upd.offer != nil && r.app.upd.offer.Version == "1.1.0" })
	d.tap(r.hit(t, "update-later"))
	r.eventually(t, "later", func() bool { return r.app.upd.offer == nil })
	if _, err := os.Stat(newPath); err == nil {
		t.Fatal("installed after 'Later'")
	}

	d.tap(r.hit(t, "update-check"))
	r.hit(t, "update-install")
	d.tap(r.hit(t, "update-install"))
	select {
	case err := <-r.done:
		r.done <- err // for the cleanup
		if !errors.Is(err, ErrRestart) {
			t.Fatalf("Run returned %v", err)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("the app did not stop for the update")
	}
	if got, err := os.ReadFile(newPath); err != nil || !bytes.Equal(got, program) {
		t.Fatalf("TECHO5_APP_NEW: %v", err)
	}
}

// VER-ECH-030 (REQ-ECH-030): a release whose manifest is not signed with the app's key is not offered,
// and the app says so.
func TestBadUpdateIsRefused(t *testing.T) {
	pub, _, _ := ed25519.GenerateKey(rand.Reader)
	_, other, _ := ed25519.GenerateKey(rand.Reader)
	srv := fakeserver.New("tok")
	defer srv.Close()
	publish(srv, other, "1.1.0", []byte("not ours"))
	r, d, newPath := updatesApp(t, srv, pub, "")
	d.tap(r.hit(t, "update-check"))
	r.eventually(t, "refused", func() bool { return r.app.upd.status == msgBadFile && !r.app.upd.busy })
	if r.has("update-install") {
		t.Error("a release with a wrong signature was offered")
	}
	if es, _ := os.ReadDir(filepath.Dir(newPath)); len(es) != 0 {
		t.Errorf("left %v", es)
	}
}

// VER-ECH-031 (REQ-ECH-031): the version the device rolled back is not offered again.
func TestRolledBackUpdateIsNotOffered(t *testing.T) {
	pub, priv, _ := ed25519.GenerateKey(rand.Reader)
	srv := fakeserver.New("tok")
	defer srv.Close()
	publish(srv, priv, "1.1.0", []byte("bad version"))
	sum := sha256.Sum256([]byte("bad version"))
	r, d, _ := updatesApp(t, srv, pub, hex.EncodeToString(sum[:]))
	d.tap(r.hit(t, "update-check"))
	r.eventually(t, "rolled back", func() bool {
		return r.app.upd.status == "Versie 1.1.0 is teruggezet en wordt niet opnieuw geïnstalleerd." && r.app.upd.offer == nil
	})
	if srv.Count("/releases/v1.1.0/buddyplan-echo-1.1.0") != 0 {
		t.Error("downloaded")
	}
}

// VER-ECH-150 (REQ-DSH-050): checking needs a login first.
func TestUpdateCheckNeedsALogin(t *testing.T) {
	r := start(t, nil)
	d := dial(t, r.socket, show8)
	d.next()
	d.tap(r.hit(t, "tab:Updates"))
	d.tap(r.hit(t, "update-check"))
	r.eventually(t, "login first", func() bool { return r.app.upd.status == msgCheckLoginFirst })
}

// VER-ECH-150 (REQ-DSH-050): after a sync the app checks by itself, at most once an hour, and offers a
// newer version over the dashboard; one put off with 'Later' is not offered again until a check by hand.
func TestUpdateCheckedByItself(t *testing.T) {
	pub, priv, _ := ed25519.GenerateKey(rand.Reader)
	srv := fakeserver.New("tok")
	defer srv.Close()
	publish(srv, priv, "1.1.0", []byte("new"))
	c := &clock{at: time.Now()}
	r, d := loggedInTo(t, srv, store.Settings{}, withClock(c), func(o *Options) {
		o.Version, o.ReleaseKey, o.Env.New, o.ReleasesURL = "1.0.0", pub, filepath.Join(t.TempDir(), "app.new"), srv.URL+"/releases"
	})
	r.eventually(t, "offered by itself", func() bool { return r.app.upd.offer != nil && r.app.upd.offer.Version == "1.1.0" })
	d.tap(r.hit(t, "update-later"))
	r.eventually(t, "put off", func() bool { return r.app.upd.offer == nil })
	checks := srv.Count("/api/app/version")

	r.onLoop(r.app.autoCheckUpdate) // within the hour: no new check
	if srv.Count("/api/app/version") != checks {
		t.Fatal("checked again within the hour")
	}
	c.add(UpdateCheckInterval)
	r.onLoop(r.app.autoCheckUpdate)
	r.eventually(t, "checked after an hour", func() bool { return srv.Count("/api/app/version") > checks && !r.app.upd.busy })
	if r.has("update-install") {
		t.Error("the version put off with 'Later' was offered again")
	}

	r.onLoop(func() { r.app.showSettings(tabUpdates) })
	d.tap(r.hit(t, "update-check"))
	r.eventually(t, "offered again by hand", func() bool { return r.app.upd.offer != nil })
}
