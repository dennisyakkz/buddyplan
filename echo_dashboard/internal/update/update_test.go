package update

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
)

// release is a GitHub release with app files, and the household's server's version.
type release struct {
	mu       sync.Mutex
	version  string // the server's; "" for 'Buddyplan dev'
	files    map[string][]byte
	fetched  []string
	srv      *httptest.Server
	priv     ed25519.PrivateKey
	serveErr error
}

func (r *release) AppVersion(context.Context) (string, error) { return r.version, r.serveErr }

func newRelease(t *testing.T, priv ed25519.PrivateKey) *release {
	t.Helper()
	r := &release{files: map[string][]byte{}, priv: priv}
	r.srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		r.mu.Lock()
		defer r.mu.Unlock()
		r.fetched = append(r.fetched, req.URL.Path)
		b, ok := r.files[req.URL.Path]
		if !ok {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		_, _ = w.Write(b)
	}))
	t.Cleanup(r.srv.Close)
	return r
}

// publish puts release version with program on GitHub, signed with r.priv, and has the server run it.
func (r *release) publish(version string, program []byte) Manifest {
	sum := sha256.Sum256(program)
	m := Manifest{Format: 1, Version: version, Echo: File{
		URL: r.srv.URL + "/v" + version + "/buddyplan-echo-" + version, Size: int64(len(program)), SHA256: hex.EncodeToString(sum[:]),
	}}
	r.put(m, program)
	return m
}

func (r *release) put(m Manifest, program []byte) {
	body, _ := json.Marshal(m)
	r.mu.Lock()
	defer r.mu.Unlock()
	r.version = m.Version
	r.files["/v"+m.Version+"/manifest.json"] = body
	r.files["/v"+m.Version+"/manifest.json.sig"] = []byte(base64.StdEncoding.EncodeToString(ed25519.Sign(r.priv, body)))
	r.files[strings.TrimPrefix(m.Echo.URL, r.srv.URL)] = program
}

func (r *release) count(suffix string) int {
	r.mu.Lock()
	defer r.mu.Unlock()
	n := 0
	for _, p := range r.fetched {
		if strings.HasSuffix(p, suffix) {
			n++
		}
	}
	return n
}

func updater(t *testing.T, r *release, pub ed25519.PublicKey) *Updater {
	t.Helper()
	return &Updater{Server: r, ReleasesURL: r.srv.URL, Key: pub, Installed: "1.2.3", NewPath: filepath.Join(t.TempDir(), "app.new")}
}

func entries(t *testing.T, dir string) []string {
	t.Helper()
	es, err := os.ReadDir(dir)
	if err != nil {
		t.Fatal(err)
	}
	var out []string
	for _, e := range es {
		out = append(out, e.Name())
	}
	return out
}

// VER-ECH-030: the bytes the release build signs, the same as the backend's (test_echo_upgrade.py).
func TestSignedMessage(t *testing.T) {
	want := "buddyplan-echo release\nversion 1.2.3\nsize 42\nsha256 " + string(bytes.Repeat([]byte("ab"), 32)) + "\n"
	if got := string(SignedMessage("1.2.3", 42, string(bytes.Repeat([]byte("ab"), 32)))); got != want {
		t.Errorf("got %q", got)
	}
}

func TestNewer(t *testing.T) {
	for _, c := range []struct {
		a, b string
		want bool
	}{
		{"1.2.4", "1.2.3", true}, {"1.10.0", "1.9.9", true}, {"2.0.0", "1.99.99", true},
		{"1.2.3", "1.2.3", false}, {"1.2.2", "1.2.3", false}, {"1.3", "1.2.3", false}, {"", "1.2.3", false},
	} {
		if got := Newer(c.a, c.b); got != c.want {
			t.Errorf("Newer(%q, %q) = %v", c.a, c.b, got)
		}
	}
}

// VER-ECH-030 (REQ-ECH-030, REQ-DSH-050): the release of the server's version is taken from GitHub; a
// newer, correctly signed program ends up at TECHO5_APP_NEW, executable, with nothing else beside it.
func TestInstallsAVerifiedRelease(t *testing.T) {
	pub, priv, _ := ed25519.GenerateKey(rand.Reader)
	r := newRelease(t, priv)
	program := bytes.Repeat([]byte("ELF!"), 5000)
	r.publish("1.3.0", program)
	u := updater(t, r, pub)
	rel, offer, err := u.Check(context.Background())
	if err != nil || !offer || rel.Version != "1.3.0" {
		t.Fatalf("check: %+v %v %v", rel, offer, err)
	}
	if err := u.Install(context.Background(), rel); err != nil {
		t.Fatal(err)
	}
	got, err := os.ReadFile(u.NewPath)
	if err != nil || !bytes.Equal(got, program) {
		t.Fatalf("program at TECHO5_APP_NEW: %v", err)
	}
	if fi, _ := os.Stat(u.NewPath); fi.Mode().Perm() != 0o755 {
		t.Errorf("mode %v", fi.Mode())
	}
	if es := entries(t, filepath.Dir(u.NewPath)); len(es) != 1 {
		t.Errorf("left beside it: %v", es)
	}
}

// VER-ECH-150 (REQ-DSH-050): no server version, no release files, the same version and a server that
// can't be asked are told apart.
func TestCheckOutcomes(t *testing.T) {
	pub, priv, _ := ed25519.GenerateKey(rand.Reader)
	r := newRelease(t, priv)
	u := updater(t, r, pub)
	if _, _, err := u.Check(context.Background()); !errors.Is(err, ErrNoServerVersion) {
		t.Errorf("dev server: %v", err)
	}
	r.version = "1.3.0"
	if rel, _, err := u.Check(context.Background()); !errors.Is(err, ErrNoRelease) || rel.Version != "1.3.0" {
		t.Errorf("no files: %+v %v", rel, err)
	}
	r.publish("1.2.3", []byte("same"))
	if _, offer, err := u.Check(context.Background()); offer || err != nil {
		t.Errorf("the installed version offered: %v %v", offer, err)
	}
	r.publish("1.2.0", []byte("older"))
	if _, offer, err := u.Check(context.Background()); offer || err != nil {
		t.Errorf("an older version offered: %v %v", offer, err)
	}
	r.serveErr = errors.New("offline")
	var se *ServerError
	if _, _, err := u.Check(context.Background()); !errors.As(err, &se) {
		t.Errorf("server down: %v", err)
	}
}

// VER-ECH-030 (REQ-ECH-030): a manifest with a wrong signature, key, version or format is refused at the
// check; a program with a wrong hash or size is not installed and leaves nothing behind.
func TestRefusesBadReleases(t *testing.T) {
	pub, priv, _ := ed25519.GenerateKey(rand.Reader)
	_, other, _ := ed25519.GenerateKey(rand.Reader)
	program := bytes.Repeat([]byte("x"), 1000)

	manifests := map[string]func(r *release){
		"signed with another key": func(r *release) { r.priv = other; r.publish("1.3.0", program) },
		"no signature": func(r *release) {
			r.publish("1.3.0", program)
			delete(r.files, "/v1.3.0/manifest.json.sig")
		},
		"changed after signing": func(r *release) {
			r.publish("1.3.0", program)
			r.files["/v1.3.0/manifest.json"] = bytes.Replace(r.files["/v1.3.0/manifest.json"], []byte(`"size":1000`), []byte(`"size":1001`), 1)
		},
		"another version than the server's": func(r *release) {
			m := r.publish("1.3.0", program)
			m.Version = "1.4.0"
			r.put(m, program)
			r.version = "1.3.0"
			r.files["/v1.3.0/manifest.json"], r.files["/v1.3.0/manifest.json.sig"] = r.files["/v1.4.0/manifest.json"], r.files["/v1.4.0/manifest.json.sig"]
		},
		"unknown format": func(r *release) {
			m := r.publish("1.3.0", program)
			m.Format = 2
			r.put(m, program)
		},
	}
	for name, spoil := range manifests {
		r := newRelease(t, priv)
		spoil(r)
		if _, offer, err := updater(t, r, pub).Check(context.Background()); offer || !errors.Is(err, ErrBadFile) {
			t.Errorf("%s: %v %v", name, offer, err)
		}
	}

	programs := map[string]func([]byte) []byte{
		"other program, same hash": func([]byte) []byte { return bytes.Repeat([]byte("y"), 1000) },
		"longer than announced":    func(p []byte) []byte { return append(p, 'z') },
		"shorter than announced":   func(p []byte) []byte { return p[:999] },
	}
	for name, spoil := range programs {
		r := newRelease(t, priv)
		m := r.publish("1.3.0", program)
		r.files[strings.TrimPrefix(m.Echo.URL, r.srv.URL)] = spoil(append([]byte(nil), program...))
		u := updater(t, r, pub)
		rel, offer, err := u.Check(context.Background())
		if !offer || err != nil {
			t.Fatalf("%s: check %v %v", name, offer, err)
		}
		if err := u.Install(context.Background(), rel); !errors.Is(err, ErrBadFile) {
			t.Errorf("%s: got %v", name, err)
		}
		if es := entries(t, filepath.Dir(u.NewPath)); len(es) != 0 {
			t.Errorf("%s: left %v", name, es)
		}
	}
}

// VER-ECH-031 (REQ-ECH-031): the version the device rolled back is neither offered nor downloaded.
func TestRolledBackVersionIsSkipped(t *testing.T) {
	pub, priv, _ := ed25519.GenerateKey(rand.Reader)
	r := newRelease(t, priv)
	m := r.publish("1.3.0", []byte("program"))
	u := updater(t, r, pub)
	u.RolledBack = m.Echo.SHA256
	rel, offer, err := u.Check(context.Background())
	if offer || err != nil {
		t.Errorf("offered: %v %v", offer, err)
	}
	if err := u.Install(context.Background(), rel); !errors.Is(err, ErrBadFile) || r.count("buddyplan-echo-1.3.0") != 0 {
		t.Errorf("installed: %v", err)
	}
}

// The key built into the app is a valid Ed25519 public key.
func TestReleaseKey(t *testing.T) {
	if len(ReleaseKey) != ed25519.PublicKeySize {
		t.Fatal("bad key")
	}
}
