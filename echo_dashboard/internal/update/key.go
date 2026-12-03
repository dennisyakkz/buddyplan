package update

import (
	"crypto/ed25519"
	"encoding/base64"
)

// releaseKeyB64 is the public half of the release key (cmd/echo-release keygen). The private half is
// kept outside the repo, by the maintainer and as a CI secret.
const releaseKeyB64 = "P7wF5k4qEhBBjkknyvvhvgdg0svgAuHgLrsFHuTfG78="

// ReleaseKey checks the releases this app installs.
var ReleaseKey = func() ed25519.PublicKey {
	b, err := base64.StdEncoding.DecodeString(releaseKeyB64)
	if err != nil || len(b) != ed25519.PublicKeySize {
		panic("update: bad release key")
	}
	return b
}()
