package update

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"io"
	"os"
	"path/filepath"
	"testing"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/api"
)

// server is the update API with one release.
type server struct {
	rel       api.EchoRelease
	program   []byte
	sig       string
	downloads int
}

func (s *server) EchoUpgrade(context.Context) (api.EchoRelease, error) { return s.rel, nil }
func (s *server) EchoSignature(context.Context) (string, error)        { return s.sig, nil }
func (s *server) Download(_ context.Context, _ string, w io.Writer, limit int64) error {
	s.downloads++
	if int64(len(s.program)) > limit {
		_, _ = w.Write(s.program[:limit])
		return api.ErrTooLarge
	}
	_, err := w.Write(s.program)
	return err
}

func signed(t *testing.T, priv ed25519.PrivateKey, version string, program []byte) *server {
	t.Helper()
	sum := sha256.Sum256(program)
	rel := api.EchoRelease{Version: version, Size: int64(len(program)), SHA256: hex.EncodeToString(sum[:])}
	sig := ed25519.Sign(priv, SignedMessage(rel.Version, rel.Size, rel.SHA256))
	return &server{rel: rel, program: program, sig: base64.StdEncoding.EncodeToString(sig)}
}

func updater(t *testing.T, s *server, pub ed25519.PublicKey) *Updater {
	t.Helper()
	return &Updater{Server: s, Key: pub, Installed: "1.2.3", NewPath: filepath.Join(t.TempDir(), "app.new")}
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

// VER-ECH-030 (REQ-ECH-030): a newer, correctly signed program is offered and ends up at TECHO5_APP_NEW,
// executable, with nothing else left beside it.
func TestInstallsAVerifiedRelease(t *testing.T) {
	pub, priv, _ := ed25519.GenerateKey(rand.Reader)
	program := bytes.Repeat([]byte("ELF!"), 5000)
	s := signed(t, priv, "1.3.0", program)
	u := updater(t, s, pub)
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

// VER-ECH-030 (REQ-ECH-030): nothing newer is not offered; a release with a wrong signature, key, hash
// or size is not installed and leaves nothing behind.
func TestRefusesBadReleases(t *testing.T) {
	pub, priv, _ := ed25519.GenerateKey(rand.Reader)
	_, other, _ := ed25519.GenerateKey(rand.Reader)
	program := bytes.Repeat([]byte("x"), 1000)

	same := signed(t, priv, "1.2.3", program)
	if _, offer, err := updater(t, same, pub).Check(context.Background()); offer || err != nil {
		t.Errorf("the installed version offered: %v %v", offer, err)
	}
	none := &server{}
	if _, offer, err := updater(t, none, pub).Check(context.Background()); offer || err != nil {
		t.Errorf("no release offered: %v %v", offer, err)
	}

	cases := map[string]func(*server){
		"signed with another key": func(s *server) { *s = *signed(t, other, "1.3.0", program) },
		"no signature":            func(s *server) { s.sig = "" },
		"signature of another version": func(s *server) {
			s.sig = signed(t, priv, "1.4.0", program).sig
		},
		"other program, same hash": func(s *server) { s.program = bytes.Repeat([]byte("y"), 1000) },
		"longer than announced":    func(s *server) { s.program = append(s.program, 'z') },
		"shorter than announced":   func(s *server) { s.program = s.program[:999] },
		"not newer":                func(s *server) { *s = *signed(t, priv, "1.2.0", program) },
	}
	for name, spoil := range cases {
		s := signed(t, priv, "1.3.0", program)
		spoil(s)
		u := updater(t, s, pub)
		if err := u.Install(context.Background(), s.rel); !errors.Is(err, ErrBadFile) {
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
	s := signed(t, priv, "1.3.0", []byte("program"))
	u := updater(t, s, pub)
	u.RolledBack = s.rel.SHA256
	if _, offer, err := u.Check(context.Background()); offer || err != nil {
		t.Errorf("offered: %v %v", offer, err)
	}
	if err := u.Install(context.Background(), s.rel); !errors.Is(err, ErrBadFile) || s.downloads != 0 {
		t.Errorf("installed: %v, %d downloads", err, s.downloads)
	}
}

// The key built into the app is a valid Ed25519 public key.
func TestReleaseKey(t *testing.T) {
	if len(ReleaseKey) != ed25519.PublicKeySize {
		t.Fatal("bad key")
	}
}
