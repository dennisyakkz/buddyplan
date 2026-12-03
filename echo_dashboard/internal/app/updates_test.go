package app

import (
	"bytes"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/fakeserver"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/store"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/update"
)

// publish puts a release of program on srv, signed with priv.
func publish(srv *fakeserver.Server, priv ed25519.PrivateKey, version string, program []byte) {
	sum := sha256.Sum256(program)
	rel := fakeserver.EchoRelease{Version: version, Size: int64(len(program)), SHA256: hex.EncodeToString(sum[:]), UploadedAt: "2026-12-03T10:15:00"}
	sig := ed25519.Sign(priv, update.SignedMessage(rel.Version, rel.Size, rel.SHA256))
	srv.Set(func(s *fakeserver.Server) {
		s.Echo, s.EchoProgram, s.EchoSig = rel, program, base64.StdEncoding.EncodeToString(sig)
	})
}

// updatesApp is an app at version 1.0.0, logged in to srv, on the tab 'Updates'.
func updatesApp(t *testing.T, srv *fakeserver.Server, pub ed25519.PublicKey, rolledBack string) (*running, *device, string) {
	t.Helper()
	newPath := filepath.Join(t.TempDir(), "app.new")
	r := start(t, &store.Settings{ServerURL: srv.URL, Token: "tok", LoggedInAs: "Ouder", DeviceID: "d"}, func(o *Options) {
		o.Version, o.ReleaseKey, o.Env.New, o.Env.RolledBack = "1.0.0", pub, newPath, rolledBack
	})
	d := dial(t, r.socket, show8)
	d.next()
	d.tap(r.hit(t, "settings"))
	d.tap(r.hit(t, "tab:Updates"))
	return r, d, newPath
}

// VER-ECH-030, VER-ECH-150 (REQ-ECH-030, REQ-DSH-050): a newer version is offered with its version and
// date; 'Later' changes nothing; 'Installeren' puts the checked program at TECHO5_APP_NEW and stops the
// app with ErrRestart (exit code 75).
func TestUpdateFromTheSettings(t *testing.T) {
	pub, priv, _ := ed25519.GenerateKey(rand.Reader)
	srv := fakeserver.New("tok")
	defer srv.Close()
	r, d, newPath := updatesApp(t, srv, pub, "")

	d.tap(r.hit(t, "update-check"))
	r.eventually(t, "no update", func() bool { return r.app.upd.status == msgNoUpdate })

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

// VER-ECH-030 (REQ-ECH-030): a version that fails the check is not installed, and the app says so.
func TestBadUpdateIsRefused(t *testing.T) {
	pub, _, _ := ed25519.GenerateKey(rand.Reader)
	_, other, _ := ed25519.GenerateKey(rand.Reader)
	srv := fakeserver.New("tok")
	defer srv.Close()
	publish(srv, other, "1.1.0", []byte("not ours"))
	r, d, newPath := updatesApp(t, srv, pub, "")
	d.tap(r.hit(t, "update-check"))
	d.tap(r.hit(t, "update-install"))
	r.eventually(t, "refused", func() bool { return r.app.upd.status == msgBadFile && !r.app.upd.installing })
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
	if srv.Count("/api/app/echo-upgrade/download") != 0 {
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
