package app

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/fakeserver"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/glance"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/store"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/syncer"
)

// withShare gives the app a share directory beside its data directory, as protocol 2 does.
func withShare(dir *string) func(*Options) {
	return func(o *Options) {
		*dir = filepath.Join(filepath.Dir(o.Env.Data), "share")
		if err := os.MkdirAll(*dir, 0o755); err != nil {
			panic(err)
		}
		o.Env.Share = *dir
	}
}

func readGlance(path string) (glance.File, bool) {
	var f glance.File
	b, err := os.ReadFile(path)
	if err != nil {
		return f, false
	}
	return f, json.Unmarshal(b, &f) == nil
}

// VER-ECH-021 (REQ-ECH-021): a logged-in app writes the glance file from its data, without the
// tasks of a hidden person; a refused token (logged out) removes it.
func TestGlanceRemovedOnLogout(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	today := data.Today(time.Now())
	srv.Set(func(s *fakeserver.Server) {
		s.Persons = []string{"Person A"}
		s.Tasks = []data.CachedTask{
			{ID: "1", Title: "Afwassen", PersonID: person(1), Date: today},
			{ID: "2", Title: "Verborgen", PersonID: person(2), Date: today},
		}
	})
	var share string
	r := start(t, &store.Settings{ServerURL: srv.URL, Token: "tok", LoggedInAs: "Ouder", DeviceID: "d",
		UserEnabled: map[int]bool{1: true, 2: false}}, withShare(&share))
	path := filepath.Join(share, glance.FileName)
	r.eventually(t, "connected", func() bool { return r.app.syncState == syncer.Connected && r.app.hasData })
	r.eventually(t, "glance file written", func() bool {
		f, ok := readGlance(path)
		return ok && len(f.Days) > 0 && f.Days[0].Date == today && len(f.Days[0].Tasks) == 1
	})
	f, _ := readGlance(path)
	if f.Days[0].Tasks[0].ID != "1" || f.SyncedAt == nil || f.Offline {
		t.Errorf("file %+v", f)
	}

	srv.Set(func(s *fakeserver.Server) { s.Token = "other" })
	r.onLoop(r.app.refresh)
	r.eventually(t, "expired", func() bool { return r.app.dash.expired })
	r.eventually(t, "glance file removed", func() bool {
		_, err := os.Stat(path)
		return os.IsNotExist(err)
	})
}

// VER-ECH-021 (REQ-ECH-021): offline is marked in the file.
func TestGlanceOffline(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	var share string
	r := start(t, &store.Settings{ServerURL: srv.URL, Token: "tok", LoggedInAs: "Ouder", DeviceID: "d"}, withShare(&share))
	path := filepath.Join(share, glance.FileName)
	r.eventually(t, "glance file written", func() bool { _, ok := readGlance(path); return ok })
	srv.Set(func(s *fakeserver.Server) { s.Status["/api/dashboard/etag"] = 500 })
	r.onLoop(r.app.refresh)
	r.eventually(t, "offline in the file", func() bool { f, ok := readGlance(path); return ok && f.Offline })
}

// VER-ECH-021 (REQ-ECH-021): under protocol 1 there is no share directory and no glance file.
func TestNoShareDirNoGlance(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	r, _ := loggedInTo(t, srv, store.Settings{})
	root := filepath.Dir(r.data)
	err := filepath.WalkDir(root, func(p string, _ os.DirEntry, err error) error {
		if err == nil && filepath.Base(p) == glance.FileName {
			t.Errorf("a glance file at %s", p)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}
