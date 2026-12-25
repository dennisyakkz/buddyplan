package main

import (
	"bytes"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"strings"
	"testing"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/update"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/version"
)

var fakeAPK = append([]byte("PK\x03\x04"), bytes.Repeat([]byte("apk"), 100)...)

// VER-ECH-032 (REQ-ECH-032, REQ-BE-077): the release files carry the programs under their release names
// and a manifest, signed over its exact bytes, that the app's updater accepts.
func TestBuildRelease(t *testing.T) {
	pub, priv, _ := ed25519.GenerateKey(rand.Reader)
	v := version.Version
	prog := []byte("arm program")
	files, err := buildRelease(priv, pub, v, prog, fakeAPK, v, 1234)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(files["buddyplan-echo-"+v], prog) || !bytes.Equal(files["buddyplan-dashboard-"+v+".apk"], fakeAPK) {
		t.Error("programs not under their release names")
	}
	body := files["manifest.json"]
	if !update.VerifyManifest(pub, body, string(files["manifest.json.sig"])) {
		t.Fatal("signature does not verify")
	}
	var m update.Manifest
	if err := json.Unmarshal(body, &m); err != nil {
		t.Fatal(err)
	}
	sum := sha256.Sum256(prog)
	base := update.ReleasesURL + "/v" + v + "/"
	if m.Format != 1 || m.Version != v || m.Echo.URL != base+"buddyplan-echo-"+v || m.Echo.Size != int64(len(prog)) ||
		m.Echo.SHA256 != hex.EncodeToString(sum[:]) || m.Dashboard.URL != base+"buddyplan-dashboard-"+v+".apk" ||
		m.Dashboard.VersionCode != 1234 || m.Dashboard.Size != int64(len(fakeAPK)) {
		t.Errorf("manifest %s", body)
	}
	if !strings.HasPrefix(update.ReleasesURL, "https://github.com/dennisyakkz/buddyplan/releases/download") {
		t.Errorf("releases at %s", update.ReleasesURL)
	}
}

// VER-ECH-032 (REQ-ECH-032): a release of another version than the apps', an APK of another version or
// without versionCode, and a key the apps don't hold are refused.
func TestBuildReleaseRefuses(t *testing.T) {
	pub, priv, _ := ed25519.GenerateKey(rand.Reader)
	otherPub, _, _ := ed25519.GenerateKey(rand.Reader)
	v := version.Version
	for name, f := range map[string]func() error{
		"other version": func() error { _, err := buildRelease(priv, pub, "99.0.0", nil, fakeAPK, "99.0.0", 1); return err },
		"not X.Y.Z":     func() error { _, err := buildRelease(priv, pub, "dev", nil, fakeAPK, "dev", 1); return err },
		"APK of another version": func() error {
			_, err := buildRelease(priv, pub, v, nil, fakeAPK, "0.0.1", 1)
			return err
		},
		"no versionCode":    func() error { _, err := buildRelease(priv, pub, v, nil, fakeAPK, v, 0); return err },
		"not an APK":        func() error { _, err := buildRelease(priv, pub, v, nil, []byte("text"), v, 1); return err },
		"key not the apps'": func() error { _, err := buildRelease(priv, otherPub, v, nil, fakeAPK, v, 1); return err },
	} {
		if f() == nil {
			t.Errorf("%s: accepted", name)
		}
	}
}
