package app

import (
	"crypto/rand"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"net/http"
	"os"
	"path/filepath"
	"testing"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/access"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/fakeserver"
)

// protocol5 starts the app as a protocol 5 device does.
func protocol5(dir *string) func(*Options) {
	share := withShare(dir)
	return func(o *Options) {
		share(o)
		o.Env.Protocol = 5
	}
}

func edKey(name string) string {
	blob := binary.BigEndian.AppendUint32(nil, 11)
	blob = append(blob, "ssh-ed25519"...)
	blob = binary.BigEndian.AppendUint32(blob, 32)
	point := make([]byte, 32)
	_, _ = rand.Read(point)
	blob = append(blob, point...)
	return "ssh-ed25519 " + base64.StdEncoding.EncodeToString(blob) + " " + name
}

func readAccess(path string) (access.File, bool) {
	b, err := os.ReadFile(path)
	if err != nil {
		return access.File{}, false
	}
	var f access.File
	return f, json.Unmarshal(b, &f) == nil
}

func revisionIs(path, rev string) func() bool {
	return func() bool { f, ok := readAccess(path); return ok && f.Revision == rev }
}

// accessQueries are the can_apply values the app sent, in order.
func accessQueries(srv *fakeserver.Server) []string {
	var out []string
	srv.Set(func(s *fakeserver.Server) {
		for i, p := range s.Requests {
			if p == "/api/app/device-access" {
				out = append(out, s.Queries[i]["can_apply"])
			}
		}
	})
	return out
}

// VER-ECH-060 (REQ-ECH-060): with SSH on, the file holds the switch, the keys and the revision, mode
// 0600; a key that is not plain is left out; with SSH off there are no keys.
func TestAccessWritten(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	key := edKey("Laptop")
	srv.Set(func(s *fakeserver.Server) {
		s.SSH, s.SSHKeys, s.Revision = true, []string{key, `command="/bin/sh" ` + key}, "r1"
	})
	var share string
	r := start(t, loggedIn(srv), protocol5(&share))
	path := filepath.Join(share, access.FileName)
	r.eventually(t, "access file written", revisionIs(path, "r1"))
	f, _ := readAccess(path)
	if !f.SSH.Enabled || len(f.SSH.AuthorizedKeys) != 1 || f.SSH.AuthorizedKeys[0] != key || f.Format != 1 {
		t.Errorf("file %+v", f)
	}
	if info, _ := os.Stat(path); info.Mode().Perm() != 0o600 {
		t.Errorf("mode %o", info.Mode().Perm())
	}

	srv.Set(func(s *fakeserver.Server) { s.SSH, s.Revision = false, "r2" })
	r.onLoop(r.app.refresh)
	r.eventually(t, "SSH off", revisionIs(path, "r2"))
	if f, _ := readAccess(path); f.SSH.Enabled || len(f.SSH.AuthorizedKeys) != 0 {
		t.Errorf("SSH off: %+v", f)
	}
}

// VER-ECH-060 (REQ-ECH-060): the file is written only when the revision changed, and a failed request
// leaves it as it is.
func TestUnchangedRevision(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	srv.Set(func(s *fakeserver.Server) { s.SSH, s.SSHKeys = true, []string{edKey("A")} })
	var share string
	r := start(t, loggedIn(srv), protocol5(&share))
	path := filepath.Join(share, access.FileName)
	r.eventually(t, "written", revisionIs(path, "r1"))
	before, _ := os.ReadFile(path)
	info, _ := os.Stat(path)

	srv.Set(func(s *fakeserver.Server) { s.SSHKeys = []string{edKey("B")} }) // same revision
	n := len(accessQueries(srv))
	r.onLoop(r.app.refresh)
	r.eventually(t, "asked again", func() bool { return len(accessQueries(srv)) > n })
	r.onLoop(func() {})
	after, _ := os.ReadFile(path)
	if info2, _ := os.Stat(path); string(after) != string(before) || !info2.ModTime().Equal(info.ModTime()) {
		t.Error("written again with the same revision")
	}

	srv.Set(func(s *fakeserver.Server) {
		s.Revision = "r2"
		s.Status["/api/app/device-access"] = http.StatusBadGateway
	})
	n = len(accessQueries(srv))
	r.onLoop(r.app.refresh)
	r.eventually(t, "asked again", func() bool { return len(accessQueries(srv)) > n })
	r.onLoop(func() {})
	if !revisionIs(path, "r1")() {
		t.Error("the file changed after a failed request")
	}
}

// VER-ECH-060 (REQ-ECH-060): under protocol 5 the app says it can apply the setting; logout and a change
// of server remove the file.
func TestAccessRemovedOnLogout(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	srv.Set(func(s *fakeserver.Server) { s.SSH, s.SSHKeys = true, []string{edKey("A")} })
	var share string
	r := start(t, loggedIn(srv), protocol5(&share))
	path := filepath.Join(share, access.FileName)
	r.eventually(t, "written", revisionIs(path, "r1"))
	if q := accessQueries(srv); q[0] != "true" {
		t.Errorf("can_apply %v", q)
	}

	srv.Set(func(s *fakeserver.Server) { s.Token = "other" })
	r.onLoop(r.app.refresh)
	r.eventually(t, "removed after logout", gone(path))

	srv.Set(func(s *fakeserver.Server) { s.Token = "tok" })
	r.onLoop(func() {
		r.app.settings.Token = "tok"
		r.app.creds.Store(&credentials{url: srv.URL, token: "tok"})
		r.app.startSync(r.app.ctx)
	})
	r.eventually(t, "written again", revisionIs(path, "r1"))
	r.onLoop(func() { r.app.clearAccess() }) // what login does once the new server took the password
	r.eventually(t, "removed after a change of server", gone(path))
}

// VER-ECH-060 (REQ-ECH-060): under protocol 4 the app still asks, saying it cannot apply the setting,
// and writes no file.
func TestNoAccessFileOldProtocol(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	srv.Set(func(s *fakeserver.Server) { s.SSH, s.SSHKeys = true, []string{edKey("A")} })
	var share string
	r := start(t, loggedIn(srv), protocol3(&share), func(o *Options) { o.Env.Protocol = 4 })
	r.eventually(t, "asked", func() bool { return len(accessQueries(srv)) > 0 })
	r.onLoop(func() {})
	if q := accessQueries(srv); q[0] != "false" {
		t.Errorf("can_apply %v", q)
	}
	if _, err := os.Stat(filepath.Join(share, access.FileName)); !os.IsNotExist(err) {
		t.Errorf("access file under protocol 4: %v", err)
	}
}
