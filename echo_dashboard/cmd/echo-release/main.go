// Command echo-release makes the wall dashboards' release files and the key that signs them
// (REQ-ECH-032): the signed manifest of a GitHub release (REQ-BE-077) and, for one more release, the
// Echo Show zip an administrator uploads on the backend's upgrades page (REQ-BE-052).
//
//	echo-release keygen -out ~/.config/buddyplan/echo-release.key
//	echo-release manifest -key ~/.config/buddyplan/echo-release.key -program bin/buddyplan-echo \
//	    -apk app-release.apk -apk-version-name X.Y.Z -apk-version-code N -out dist/
//	echo-release pack -key ~/.config/buddyplan/echo-release.key -program bin/buddyplan-echo -out buddyplan-echo-X.Y.Z.zip
//
// manifest copies the program and the APK into -out under their release names and writes
// manifest.json and manifest.json.sig beside them; scripts/release_apps.sh calls it.
//
// keygen prints the public key for internal/update/key.go. The private key never goes in the repo; CI
// passes it in BUDDYPLAN_ECHO_RELEASE_KEY instead of -key.
package main

import (
	"archive/zip"
	"bytes"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"crypto/x509"
	"debug/elf"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"errors"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/api"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/update"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/version"
)

func main() {
	if len(os.Args) < 2 {
		usage()
	}
	var err error
	switch os.Args[1] {
	case "keygen":
		err = keygen(os.Args[2:])
	case "pack":
		err = pack(os.Args[2:])
	case "manifest":
		err = manifestCmd(os.Args[2:])
	default:
		usage()
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "echo-release:", err)
		os.Exit(1)
	}
}

func usage() {
	fmt.Fprintln(os.Stderr, "usage: echo-release keygen -out FILE\n"+
		"       echo-release manifest [-key FILE] -program FILE -apk FILE -apk-version-name X.Y.Z -apk-version-code N [-version X.Y.Z] -out DIR\n"+
		"       echo-release pack [-key FILE] -program FILE [-version X.Y.Z] -out FILE")
	os.Exit(2)
}

func keygen(args []string) error {
	fs := flag.NewFlagSet("keygen", flag.ExitOnError)
	out := fs.String("out", "", "where to write the private key (PEM); it must not exist")
	_ = fs.Parse(args)
	if *out == "" {
		usage()
	}
	pub, priv, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		return err
	}
	der, err := x509.MarshalPKCS8PrivateKey(priv)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(*out), 0o700); err != nil {
		return err
	}
	f, err := os.OpenFile(*out, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
	if err != nil {
		return err
	}
	if err := pem.Encode(f, &pem.Block{Type: "PRIVATE KEY", Bytes: der}); err != nil {
		f.Close()
		return err
	}
	if err := f.Close(); err != nil {
		return err
	}
	fmt.Printf("private key: %s (keep it out of the repo)\npublic key for internal/update/key.go: %s\n", *out, base64.StdEncoding.EncodeToString(pub))
	return nil
}

func loadKey(path string) (ed25519.PrivateKey, error) {
	var b []byte
	var err error
	if path != "" {
		b, err = os.ReadFile(path)
	} else if env := os.Getenv("BUDDYPLAN_ECHO_RELEASE_KEY"); env != "" {
		b = []byte(env)
	} else {
		return nil, errors.New("no key: give -key or set BUDDYPLAN_ECHO_RELEASE_KEY")
	}
	if err != nil {
		return nil, err
	}
	block, _ := pem.Decode(b)
	if block == nil {
		return nil, errors.New("the key is not PEM")
	}
	k, err := x509.ParsePKCS8PrivateKey(block.Bytes)
	if err != nil {
		return nil, err
	}
	priv, ok := k.(ed25519.PrivateKey)
	if !ok {
		return nil, errors.New("the key is not Ed25519")
	}
	return priv, nil
}

func pack(args []string) error {
	fs := flag.NewFlagSet("pack", flag.ExitOnError)
	keyPath := fs.String("key", "", "the private key (PEM); else BUDDYPLAN_ECHO_RELEASE_KEY")
	program := fs.String("program", "", "the ARM build of cmd/buddyplan-echo")
	ver := fs.String("version", version.Version, "the program's version")
	out := fs.String("out", "", "the release file to write (.zip)")
	_ = fs.Parse(args)
	if *program == "" || *out == "" {
		usage()
	}
	priv, err := loadKey(*keyPath)
	if err != nil {
		return err
	}
	prog, err := os.ReadFile(*program)
	if err != nil {
		return err
	}
	if err := checkProgram(*program, len(prog)); err != nil {
		return err
	}
	sum := sha256.Sum256(prog)
	rel := api.EchoRelease{Version: *ver, Size: int64(len(prog)), SHA256: hex.EncodeToString(sum[:])}
	if !update.Newer(rel.Version, "0.0.0") {
		return fmt.Errorf("version %q is not X.Y.Z", rel.Version)
	}
	sig := base64.StdEncoding.EncodeToString(ed25519.Sign(priv, update.SignedMessage(rel.Version, rel.Size, rel.SHA256)))
	if !update.Verify(update.ReleaseKey, rel, sig) {
		return errors.New("this key is not the one in internal/update/key.go: the app would refuse the release")
	}
	manifest, err := json.Marshal(map[string]any{"version": rel.Version, "size": rel.Size, "sha256": rel.SHA256})
	if err != nil {
		return err
	}

	f, err := os.Create(*out)
	if err != nil {
		return err
	}
	zw := zip.NewWriter(f)
	for _, e := range []struct {
		name string
		data []byte
	}{{"buddyplan-echo", prog}, {"release.json", manifest}, {"release.sig", []byte(sig + "\n")}} {
		w, err := zw.Create(e.name)
		if err == nil {
			_, err = w.Write(e.data)
		}
		if err != nil {
			f.Close()
			return err
		}
	}
	if err := zw.Close(); err != nil {
		f.Close()
		return err
	}
	if err := f.Close(); err != nil {
		return err
	}
	fmt.Printf("%s: version %s, %d bytes, sha256 %s\n", *out, rel.Version, rel.Size, rel.SHA256)
	return nil
}

// checkProgram refuses what the device can't run: anything but a 32-bit ARM Linux program up to 128 MB.
func checkProgram(path string, size int) error {
	if size > update.MaxSize {
		return errors.New("the program is larger than 128 MB")
	}
	f, err := elf.Open(path)
	if err != nil {
		return fmt.Errorf("not a program: %w", err)
	}
	defer f.Close()
	if f.Class != elf.ELFCLASS32 || f.Machine != elf.EM_ARM {
		return fmt.Errorf("not a 32-bit ARM program (%v, %v): build with GOOS=linux GOARCH=arm GOARM=7", f.Class, f.Machine)
	}
	return nil
}

// releaseFiles is what manifest puts in a release: file name -> bytes, manifest.json and its signature
// included.
type releaseFiles map[string][]byte

// buildRelease makes the release files of version from the Echo program and the tablet's APK, signed
// with priv, and checks them against pub, the key the apps hold (REQ-BE-077, REQ-ECH-032).
func buildRelease(priv ed25519.PrivateKey, pub ed25519.PublicKey, ver string, prog, apk []byte, apkName string, apkCode int) (releaseFiles, error) {
	if !update.Newer(ver, "0.0.0") {
		return nil, fmt.Errorf("version %q is not X.Y.Z", ver)
	}
	if ver != version.Version {
		return nil, fmt.Errorf("version %s is not the Echo app's own (%s): run scripts/bump_version.py", ver, version.Version)
	}
	if apkName != ver {
		return nil, fmt.Errorf("the APK is version %q, not %s", apkName, ver)
	}
	if apkCode <= 0 {
		return nil, errors.New("the APK has no versionCode")
	}
	if len(apk) < 4 || !bytes.Equal(apk[:4], []byte("PK\x03\x04")) {
		return nil, errors.New("the APK is not an APK")
	}
	if int64(len(apk)) > update.MaxSize {
		return nil, errors.New("the APK is larger than 128 MB")
	}
	echoName := "buddyplan-echo-" + ver
	dashName := "buddyplan-dashboard-" + ver + ".apk"
	file := func(name string, b []byte, code int) update.File {
		sum := sha256.Sum256(b)
		return update.File{URL: update.ReleasesURL + "/v" + ver + "/" + name, Size: int64(len(b)), SHA256: hex.EncodeToString(sum[:]), VersionCode: code}
	}
	m := update.Manifest{Format: update.ManifestFormat, Version: ver, Dashboard: file(dashName, apk, apkCode), Echo: file(echoName, prog, 0)}
	body, err := json.MarshalIndent(m, "", "  ")
	if err != nil {
		return nil, err
	}
	body = append(body, '\n')
	sig := base64.StdEncoding.EncodeToString(ed25519.Sign(priv, body))
	if !update.VerifyManifest(pub, body, sig) {
		return nil, errors.New("this key is not the one in internal/update/key.go: the app would refuse the release")
	}
	return releaseFiles{echoName: prog, dashName: apk, "manifest.json": body, "manifest.json.sig": []byte(sig + "\n")}, nil
}

func manifestCmd(args []string) error {
	fs := flag.NewFlagSet("manifest", flag.ExitOnError)
	keyPath := fs.String("key", "", "the private key (PEM); else BUDDYPLAN_ECHO_RELEASE_KEY")
	program := fs.String("program", "", "the ARM build of cmd/buddyplan-echo")
	apkPath := fs.String("apk", "", "the signed release APK of the wall tablet app")
	apkName := fs.String("apk-version-name", "", "the APK's versionName (aapt2 dump badging)")
	apkCode := fs.Int("apk-version-code", 0, "the APK's versionCode (aapt2 dump badging)")
	ver := fs.String("version", version.Version, "the release's version")
	out := fs.String("out", "", "the directory to write the release files to")
	_ = fs.Parse(args)
	if *program == "" || *apkPath == "" || *out == "" {
		usage()
	}
	priv, err := loadKey(*keyPath)
	if err != nil {
		return err
	}
	prog, err := os.ReadFile(*program)
	if err != nil {
		return err
	}
	if err := checkProgram(*program, len(prog)); err != nil {
		return err
	}
	apk, err := os.ReadFile(*apkPath)
	if err != nil {
		return err
	}
	files, err := buildRelease(priv, update.ReleaseKey, *ver, prog, apk, *apkName, *apkCode)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(*out, 0o755); err != nil {
		return err
	}
	var names []string
	for name, b := range files {
		mode := os.FileMode(0o644)
		if strings.HasPrefix(name, "buddyplan-echo-") {
			mode = 0o755
		}
		if err := os.WriteFile(filepath.Join(*out, name), b, mode); err != nil {
			return err
		}
		names = append(names, name)
	}
	fmt.Printf("%s: release %s: %s\n", *out, *ver, strings.Join(names, ", "))
	return nil
}
