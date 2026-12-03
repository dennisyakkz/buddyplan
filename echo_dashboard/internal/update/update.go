// Package update is the Echo Show app's self-update (REQ-ECH-030, REQ-ECH-031): it asks the household's
// server for a newer program, checks it against the release key built into the app, and puts it where
// the device takes it from. The release build signs; see cmd/echo-release.
package update

import (
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
	"hash"
	"io"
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

// Server is the part of api.Client the updater uses.
type Server interface {
	EchoUpgrade(ctx context.Context) (api.EchoRelease, error)
	EchoSignature(ctx context.Context) (string, error)
	Download(ctx context.Context, path string, w io.Writer, limit int64) error
}

// Updater checks for and installs a newer program.
type Updater struct {
	Server     Server
	Key        ed25519.PublicKey
	Installed  string // this program's version
	NewPath    string // TECHO5_APP_NEW
	RolledBack string // TECHO5_APP_ROLLED_BACK: the SHA-256 of a version never to install again
}

// Check gives the server's release and whether it is one to offer: newer than this program and not
// the version the device rolled back (REQ-ECH-031).
func (u *Updater) Check(ctx context.Context) (api.EchoRelease, bool, error) {
	r, err := u.Server.EchoUpgrade(ctx)
	if err != nil {
		return r, false, err
	}
	if r.Version == "" || !Newer(r.Version, u.Installed) {
		return r, false, nil
	}
	if rb := strings.TrimSpace(u.RolledBack); rb != "" && strings.EqualFold(rb, r.SHA256) {
		return r, false, nil
	}
	return r, true, nil
}

// Install downloads r, checks its signature, size and SHA-256, and puts it at NewPath: written beside it,
// then renamed there. After it returns nil the app exits with host.RestartCode. A release that fails a
// check gives ErrBadFile and leaves nothing at NewPath.
func (u *Updater) Install(ctx context.Context, r api.EchoRelease) error {
	if u.NewPath == "" {
		return errors.New("update: TECHO5_APP_NEW is not set")
	}
	if rb := strings.TrimSpace(u.RolledBack); rb != "" && strings.EqualFold(rb, r.SHA256) {
		return ErrBadFile
	}
	if r.Size <= 0 || r.Size > MaxSize || !Newer(r.Version, u.Installed) {
		return ErrBadFile
	}
	sig, err := u.Server.EchoSignature(ctx)
	if err != nil {
		return err
	}
	if !Verify(u.Key, r, sig) {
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
	err = u.Server.Download(ctx, "api/app/echo-upgrade/download", cw, r.Size)
	if errors.Is(err, api.ErrTooLarge) {
		err = ErrBadFile
	}
	if err == nil {
		err = check(cw, h, r)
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

func check(cw *countingWriter, h hash.Hash, r api.EchoRelease) error {
	if cw.n != r.Size || !strings.EqualFold(hex.EncodeToString(h.Sum(nil)), r.SHA256) {
		return ErrBadFile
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
