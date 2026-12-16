package access

import (
	"crypto/rand"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func str(b []byte) []byte {
	out := binary.BigEndian.AppendUint32(nil, uint32(len(b)))
	return append(out, b...)
}

func random(n int) []byte {
	b := make([]byte, n)
	_, _ = rand.Read(b)
	return b
}

// Key builds a public key line of the given type; bits is used for RSA.
func Key(typ string, bits int) string {
	blob := str([]byte(typ))
	switch {
	case typ == "ssh-rsa":
		n := random(bits / 8)
		n[0] |= 0x80
		blob = append(blob, str([]byte{1, 0, 1})...)
		blob = append(blob, str(append([]byte{0}, n...))...)
	case strings.Contains(typ, "nistp"):
		curve := strings.TrimSuffix(typ[strings.LastIndex(typ, "-")+1:], "@openssh.com")
		blob = append(blob, str([]byte(curve))...)
		blob = append(blob, str(append([]byte{4}, random(64)...))...)
	default:
		blob = append(blob, str(random(32))...)
	}
	if strings.HasPrefix(typ, "sk-") {
		blob = append(blob, str([]byte("ssh:"))...)
	}
	return typ + " " + base64.StdEncoding.EncodeToString(blob) + " Laptop"
}

// VER-ECH-060 (REQ-ECH-060): the key types the device takes, and nothing else.
func TestBadKeyLeftOut(t *testing.T) {
	for _, typ := range []string{"ssh-ed25519", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521",
		"sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com"} {
		if !ValidKey(Key(typ, 0)) {
			t.Errorf("%s refused", typ)
		}
	}
	if !ValidKey(Key("ssh-rsa", 3072)) {
		t.Error("RSA 3072 refused")
	}
	good := Key("ssh-ed25519", 0)
	f := strings.Fields(good)
	bad := map[string]string{
		"RSA 2048":       Key("ssh-rsa", 2048),
		"options":        `command="/bin/sh" ` + good,
		"other type":     "ssh-dss " + f[1],
		"type mismatch":  "ssh-rsa " + f[1],
		"bad base64":     "ssh-ed25519 !!!",
		"cut short":      "ssh-ed25519 " + f[1][:20],
		"no key":         "ssh-ed25519",
		"two lines":      good + "\n" + good,
		"trailing bytes": "ssh-ed25519 " + base64.StdEncoding.EncodeToString(append(mustDecode(f[1]), 0, 0, 0, 0)),
	}
	for name, line := range bad {
		if ValidKey(line) {
			t.Errorf("%s taken", name)
		}
	}
	lines := []string{good, bad["options"]}
	for range MaxKeys + 1 {
		lines = append(lines, Key("ssh-ed25519", 0))
	}
	kept, left := Clean(lines)
	if len(kept) != MaxKeys || kept[0] != good || len(left) != 3 || left[0] != bad["options"] {
		t.Errorf("kept %d, left %d", len(kept), len(left))
	}
}

func mustDecode(s string) []byte {
	b, err := base64.StdEncoding.DecodeString(s)
	if err != nil {
		panic(err)
	}
	return b
}

// VER-ECH-060 (REQ-ECH-060): the file has the protocol's format, mode 0600, and no keys with SSH off.
func TestWriteAccess(t *testing.T) {
	dir := t.TempDir()
	w := &Writer{Dir: dir}
	key := Key("ssh-ed25519", 0)
	if err := w.Write(File{Revision: "7", SSH: SSH{Enabled: true, AuthorizedKeys: []string{key}}}); err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(dir, FileName)
	info, err := os.Stat(path)
	if err != nil || info.Mode().Perm() != 0o600 {
		t.Fatalf("stat %v %v", info, err)
	}
	b, _ := os.ReadFile(path)
	var m map[string]any
	if err := json.Unmarshal(b, &m); err != nil {
		t.Fatal(err)
	}
	ssh := m["ssh"].(map[string]any)
	if len(m) != 3 || m["format"] != float64(1) || m["revision"] != "7" || ssh["enabled"] != true ||
		len(ssh["authorized_keys"].([]any)) != 1 || ssh["authorized_keys"].([]any)[0] != key {
		t.Errorf("file %s", b)
	}

	if err := w.Write(File{Revision: "8", SSH: SSH{Enabled: false, AuthorizedKeys: []string{key}}}); err != nil {
		t.Fatal(err)
	}
	b, _ = os.ReadFile(path)
	if !strings.Contains(string(b), `"authorized_keys": []`) || !strings.Contains(string(b), `"enabled": false`) {
		t.Errorf("SSH off: %s", b)
	}
	entries, _ := os.ReadDir(dir)
	if len(entries) != 1 {
		t.Errorf("left beside it: %v", entries)
	}
	if err := w.Remove(); err != nil {
		t.Fatal(err)
	}
	if err := w.Remove(); err != nil {
		t.Errorf("second remove: %v", err)
	}
	if err := (&Writer{}).Write(File{}); err != nil {
		t.Errorf("no dir: %v", err)
	}
}
