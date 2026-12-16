// Package access writes the access file: whether the device's SSH server runs and which public keys may
// log in as root, as the app's server sets it for this device (REQ-ECH-060, PROTOCOL.md "The access
// file", format 1).
//
// The file is a contract with the TECHO5 OS. A change to what lands in it must be reported to the OS
// side (echo_dashboard/CLAUDE.md).
package access

import (
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"errors"
	"io/fs"
	"math/big"
	"os"
	"path/filepath"
	"strings"
)

const (
	// Format is the access format written.
	Format = 1
	// FileName is the file in the share directory.
	FileName = "access.json"
	// MaxKeys is the most keys the device takes.
	MaxKeys = 10
	// MinRSABits is the shortest RSA key taken, as on the server (REQ-BE-161).
	MinRSABits = 3072
)

// File is the access file.
type File struct {
	Format   int    `json:"format"`
	Revision string `json:"revision"`
	SSH      SSH    `json:"ssh"`
}

// SSH is the SSH setting.
type SSH struct {
	Enabled        bool     `json:"enabled"`
	AuthorizedKeys []string `json:"authorized_keys"`
}

// curves are the key types taken, with the curve an ECDSA key must name ("" for none).
var curves = map[string]string{
	"ssh-ed25519":                        "",
	"ssh-rsa":                            "",
	"ecdsa-sha2-nistp256":                "nistp256",
	"ecdsa-sha2-nistp384":                "nistp384",
	"ecdsa-sha2-nistp521":                "nistp521",
	"sk-ssh-ed25519@openssh.com":         "",
	"sk-ecdsa-sha2-nistp256@openssh.com": "nistp256",
}

func readString(b []byte) (s, rest []byte, ok bool) {
	if len(b) < 4 {
		return nil, nil, false
	}
	n := binary.BigEndian.Uint32(b)
	if uint64(n) > uint64(len(b)-4) {
		return nil, nil, false
	}
	return b[4 : 4+n], b[4+n:], true
}

// ValidKey reports whether line is a plain public key of a type the device takes: no options in front,
// a key that matches its type and, for RSA, at least MinRSABits bits.
func ValidKey(line string) bool {
	if strings.ContainsAny(line, "\r\n") {
		return false
	}
	f := strings.Fields(line)
	if len(f) < 2 {
		return false
	}
	curve, ok := curves[f[0]]
	if !ok {
		return false
	}
	blob, err := base64.StdEncoding.Strict().DecodeString(f[1])
	if err != nil {
		return false
	}
	typ, rest, ok := readString(blob)
	if !ok || string(typ) != f[0] {
		return false
	}
	switch {
	case f[0] == "ssh-rsa":
		var n []byte
		if _, rest, ok = readString(rest); !ok { // exponent
			return false
		}
		if n, rest, ok = readString(rest); !ok || new(big.Int).SetBytes(n).BitLen() < MinRSABits {
			return false
		}
	case curve != "":
		var c []byte
		if c, rest, ok = readString(rest); !ok || string(c) != curve {
			return false
		}
		if _, rest, ok = readString(rest); !ok {
			return false
		}
	default:
		var p []byte
		if p, rest, ok = readString(rest); !ok || len(p) != 32 {
			return false
		}
	}
	if strings.HasPrefix(f[0], "sk-") {
		if _, rest, ok = readString(rest); !ok { // application
			return false
		}
	}
	return len(rest) == 0
}

// Clean keeps the lines that are valid keys, at most MaxKeys, and returns the ones left out.
func Clean(lines []string) (kept, left []string) {
	kept = []string{}
	for _, l := range lines {
		if ValidKey(l) && len(kept) < MaxKeys {
			kept = append(kept, l)
		} else {
			left = append(left, l)
		}
	}
	return kept, left
}

// Writer writes the file in Dir (TECHO5_APP_SHARE); with Dir "" it does nothing.
type Writer struct {
	Dir string
}

func (w *Writer) path() string { return filepath.Join(w.Dir, FileName) }

// Write puts the file in place: written beside it with mode 0600, then renamed. With SSH off it holds
// no keys.
func (w *Writer) Write(f File) error {
	if w.Dir == "" {
		return nil
	}
	f.Format = Format
	if !f.SSH.Enabled || f.SSH.AuthorizedKeys == nil {
		f.SSH.AuthorizedKeys = []string{}
	}
	b, err := json.MarshalIndent(f, "", "  ")
	if err != nil {
		return err
	}
	tmp, err := os.CreateTemp(w.Dir, FileName+".*.part")
	if err != nil {
		return err
	}
	name := tmp.Name()
	defer os.Remove(name) // gone after the rename; cleans up otherwise
	if err := tmp.Chmod(0o600); err != nil {
		tmp.Close()
		return err
	}
	if _, err := tmp.Write(b); err != nil {
		tmp.Close()
		return err
	}
	if err := tmp.Sync(); err != nil {
		tmp.Close()
		return err
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	if err := os.Rename(name, w.path()); err != nil {
		return err
	}
	if d, err := os.Open(w.Dir); err == nil {
		_ = d.Sync()
		d.Close()
	}
	return nil
}

// Remove takes the file away; a missing file is fine.
func (w *Writer) Remove() error {
	if w.Dir == "" {
		return nil
	}
	if err := os.Remove(w.path()); err != nil && !errors.Is(err, fs.ErrNotExist) {
		return err
	}
	return nil
}
