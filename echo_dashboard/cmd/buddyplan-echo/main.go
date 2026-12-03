// Command buddyplan-echo is the Buddyplan wall dashboard for an Echo Show running TECHO5. The device
// starts it and shows its screen (../../PROTOCOL.md). For now it shows a placeholder: the port of
// dashboard_app is still to be built (../../CLAUDE.md).
package main

import (
	"errors"
	"image"
	"log"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/host"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/ui"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/version"

	// PROTOCOL.md promises neither a time zone database nor CA certificates on the device, so the
	// binary carries its own: "today" is taken in the zone from the settings (REQ-DSH-006), and an
	// https server address must work. The fallback roots are used only when the system has none.
	_ "golang.org/x/crypto/x509roots/fallback"
	_ "time/tzdata"
)

func main() {
	env, err := host.FromEnv()
	if err != nil {
		log.Fatal(err)
	}
	log.Printf("buddyplan-echo %s on TECHO5 %s (protocol %d), data in %s", version.Version, env.OSVersion, env.Protocol, env.Data)
	ln, err := host.Listen(env.Socket)
	if err != nil {
		log.Fatal(err)
	}
	for {
		c, err := host.Accept(ln)
		if errors.Is(err, host.ErrProtocol) {
			log.Print(err)
			continue
		}
		if err != nil {
			log.Fatal(err)
		}
		serve(c, env)
	}
}

// serve is one connection: the whole screen first, then whatever the device sends until it lets go.
func serve(c *host.Conn, env host.Env) {
	defer c.Close()
	frame := image.NewRGBA(image.Rect(0, 0, c.Hello.W, c.Hello.H))
	ui.Placeholder(frame, version.Version, env.OSVersion)
	if err := c.DrawRaw(frame, frame.Rect); err != nil {
		return
	}
	for {
		if _, err := c.Next(); err != nil {
			return
		}
	}
}
