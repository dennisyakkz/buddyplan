// Command echo-release makes the Echo Show app's release file, which an administrator uploads on the
// backend's upgrades page (REQ-BE-052), and the key that signs it (REQ-ECH-030).
//
//	echo-release keygen -out ~/.config/buddyplan/echo-release.key
//	echo-release pack -key ~/.config/buddyplan/echo-release.key -program bin/buddyplan-echo -out buddyplan-echo-X.Y.Z.zip
//
// keygen prints the public key for internal/update/key.go. The private key never goes in the repo; CI
// passes it in BUDDYPLAN_ECHO_RELEASE_KEY instead of -key.
package main

import (
	"archive/zip"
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
	default:
		usage()
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "echo-release:", err)
		os.Exit(1)
	}
}

func usage() {
	fmt.Fprintln(os.Stderr, "usage: echo-release keygen -out FILE | pack [-key FILE] -program FILE [-version X.Y.Z] -out FILE")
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
