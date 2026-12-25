// Package update is the Echo Show app's self-update (REQ-DSH-050, REQ-ECH-030, REQ-ECH-031): it asks the
// household's server which release it runs, takes that release's signed manifest and program from the
// Buddyplan repository's GitHub releases (REQ-BE-077), checks them against the release key built into the
// app, and puts the program where the device takes it from. The release build signs; see cmd/echo-release.
package update

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/api"
)

// MaxSize is the largest program the device accepts (PROTOCOL.md, "Updating").
const MaxSize = 128 << 20

// ErrBadFile is a release that fails a check: it is not installed.
var ErrBadFile = errors.New("update: het bestand klopt niet")

// SignedMessage is what the release build signs for a program; backend/app/services/
// echo_upgrade_service.py builds the same bytes.
func SignedMessage(version string, size int64, sha256Hex string) []byte {
	return fmt.Appendf(nil, "buddyplan-echo release\nversion %s\nsize %d\nsha256 %s\n", version, size, sha256Hex)
}

// Verify checks a base64 signature of a release against key.
func Verify(key ed25519.PublicKey, r api.EchoRelease, sigB64 string) bool {
	sig, err := base64.StdEncoding.DecodeString(strings.TrimSpace(sigB64))
	if err != nil || len(sig) != ed25519.SignatureSize || len(key) != ed25519.PublicKeySize {
		return false
	}
	return ed25519.Verify(key, SignedMessage(r.Version, r.Size, strings.ToLower(r.SHA256)), sig)
}

var versionRE = regexp.MustCompile(`^(\d+)\.(\d+)\.(\d+)$`)

func parseVersion(v string) ([3]int, bool) {
	m := versionRE.FindStringSubmatch(strings.TrimSpace(v))
	if m == nil {
		return [3]int{}, false
	}
	var out [3]int
	for i := range out {
		out[i], _ = strconv.Atoi(m[i+1])
	}
	return out, true
}

// Newer is true when version a is a later X.Y.Z than b; false when either is not X.Y.Z.
func Newer(a, b string) bool {
	va, ok1 := parseVersion(a)
	vb, ok2 := parseVersion(b)
	if !ok1 || !ok2 {
		return false
	}
	for i := range va {
		if va[i] != vb[i] {
			return va[i] > vb[i]
		}
	}
	return false
}

// ReleasesURL is where the Buddyplan releases' files are: <ReleasesURL>/v<X.Y.Z>/<file>.
const ReleasesURL = "https://github.com/dennisyakkz/buddyplan/releases/download"

// ManifestFormat is the manifest's format number (REQ-BE-077).
const ManifestFormat = 1

const maxManifest = 64 << 10

// File is one app's file in a release.
type File struct {
	URL         string `json:"url"`
	Size        int64  `json:"size"`
	SHA256      string `json:"sha256"`
	VersionCode int    `json:"version_code,omitempty"`
}

// Manifest describes a release's app files; manifest.json.sig signs its exact bytes.
type Manifest struct {
	Format    int    `json:"format"`
	Version   string `json:"version"`
	Dashboard File   `json:"dashboard"`
	Echo      File   `json:"echo"`
}

// ManifestURL is the manifest of release version under base.
func ManifestURL(base, version string) string {
	return strings.TrimRight(base, "/") + "/v" + version + "/manifest.json"
}

// VerifyManifest checks the base64 signature of a manifest's bytes against key.
func VerifyManifest(key ed25519.PublicKey, body []byte, sigB64 string) bool {
	sig, err := base64.StdEncoding.DecodeString(strings.TrimSpace(sigB64))
	if err != nil || len(sig) != ed25519.SignatureSize || len(key) != ed25519.PublicKeySize {
		return false
	}
	return ed25519.Verify(key, body, sig)
}

// Server is the part of api.Client the updater uses: which release the household's server runs.
type Server interface {
	AppVersion(ctx context.Context) (string, error)
}

var (
	// ErrNoServerVersion is a server without a release version ('Buddyplan dev').
	ErrNoServerVersion = errors.New("update: de server heeft geen releaseversie")
	// ErrNoRelease is a release without app files.
	ErrNoRelease = errors.New("update: geen app-bestanden bij deze release")
)

// ServerError is a failure to ask the household's server, as opposed to GitHub.
type ServerError struct{ Err error }

func (e *ServerError) Error() string { return "update: server: " + e.Err.Error() }
func (e *ServerError) Unwrap() error { return e.Err }

// Release is what Check found: the server's version and its Echo program.
type Release struct {
	Version string
	Echo    File
}

// Updater checks for and installs a newer program.
type Updater struct {
	Server      Server
	HTTP        *http.Client // for GitHub; http.DefaultClient when nil
	ReleasesURL string       // ReleasesURL when ""
	Key         ed25519.PublicKey
	Installed   string // this program's version
	NewPath     string // TECHO5_APP_NEW
	RolledBack  string // TECHO5_APP_ROLLED_BACK: the SHA-256 of a version never to install again
}

type notFound struct{}

func (notFound) Error() string { return "update: not found" }

func (u *Updater) get(ctx context.Context, url string, w io.Writer, limit int64) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return err
	}
	hc := u.HTTP
	if hc == nil {
		hc = http.DefaultClient
	}
	resp, err := hc.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	switch {
	case resp.StatusCode == http.StatusNotFound:
		return notFound{}
	case resp.StatusCode < 200 || resp.StatusCode > 299:
		return fmt.Errorf("update: %s: HTTP %d", url, resp.StatusCode)
	}
	n, err := io.Copy(w, io.LimitReader(resp.Body, limit+1))
	if err != nil {
		return err
	}
	if n > limit {
		return api.ErrTooLarge
	}
	return nil
}

// Check gives the release of the server's version and whether it is one to offer: newer than this
// program and not the version the device rolled back (REQ-ECH-031). A manifest that does not check out
// gives ErrBadFile; a release without one ErrNoRelease, with Release.Version set.
func (u *Updater) Check(ctx context.Context) (Release, bool, error) {
	v, err := u.Server.AppVersion(ctx)
	if err != nil {
		return Release{}, false, &ServerError{err}
	}
	if v == "" {
		return Release{}, false, ErrNoServerVersion
	}
	rel := Release{Version: v}
	base := u.ReleasesURL
	if base == "" {
		base = ReleasesURL
	}
	var body, sig bytes.Buffer
	if err := u.get(ctx, ManifestURL(base, v), &body, maxManifest); err != nil {
		if errors.As(err, &notFound{}) {
			return rel, false, ErrNoRelease
		}
		return rel, false, err
	}
	if err := u.get(ctx, ManifestURL(base, v)+".sig", &sig, 1024); err != nil {
		if errors.As(err, &notFound{}) {
			return rel, false, ErrBadFile
		}
		return rel, false, err
	}
	if !VerifyManifest(u.Key, body.Bytes(), sig.String()) {
		return rel, false, ErrBadFile
	}
	var m Manifest
	if err := json.Unmarshal(body.Bytes(), &m); err != nil || m.Format != ManifestFormat || m.Version != v || m.Echo.URL == "" {
		return rel, false, ErrBadFile
	}
	rel.Echo = m.Echo
	if !Newer(v, u.Installed) {
		return rel, false, nil
	}
	if rb := strings.TrimSpace(u.RolledBack); rb != "" && strings.EqualFold(rb, m.Echo.SHA256) {
		return rel, false, nil
	}
	return rel, true, nil
}

// Install downloads r's program, checks its size and SHA-256 against the manifest Check verified, and
// puts it at NewPath: written beside it, then renamed there. After it returns nil the app exits with
// host.RestartCode. A program that fails a check gives ErrBadFile and leaves nothing at NewPath.
func (u *Updater) Install(ctx context.Context, r Release) error {
	if u.NewPath == "" {
		return errors.New("update: TECHO5_APP_NEW is not set")
	}
	if rb := strings.TrimSpace(u.RolledBack); rb != "" && strings.EqualFold(rb, r.Echo.SHA256) {
		return ErrBadFile
	}
	if r.Echo.Size <= 0 || r.Echo.Size > MaxSize || !Newer(r.Version, u.Installed) {
		return ErrBadFile
	}

	dir := filepath.Dir(u.NewPath)
	f, err := os.CreateTemp(dir, filepath.Base(u.NewPath)+".*.part")
	if err != nil {
		return err
	}
	tmp := f.Name()
	defer os.Remove(tmp) // gone after the rename; cleans up otherwise
	h := sha256.New()
	cw := &countingWriter{w: io.MultiWriter(f, h)}
	err = u.get(ctx, r.Echo.URL, cw, r.Echo.Size)
	if errors.Is(err, api.ErrTooLarge) {
		err = ErrBadFile
	}
	if err == nil && (cw.n != r.Echo.Size || !strings.EqualFold(hex.EncodeToString(h.Sum(nil)), r.Echo.SHA256)) {
		err = ErrBadFile
	}
	if err == nil {
		err = f.Chmod(0o755)
	}
	if err == nil {
		err = f.Sync()
	}
	if cerr := f.Close(); err == nil {
		err = cerr
	}
	if err != nil {
		return err
	}
	if err := os.Rename(tmp, u.NewPath); err != nil {
		return err
	}
	if d, err := os.Open(dir); err == nil {
		_ = d.Sync()
		d.Close()
	}
	return nil
}

type countingWriter struct {
	w io.Writer
	n int64
}

func (c *countingWriter) Write(p []byte) (int, error) {
	n, err := c.w.Write(p)
	c.n += int64(n)
	return n, err
}
