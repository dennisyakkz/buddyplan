// Command buddyplan-echo is the Buddyplan wall dashboard for an Echo Show running TECHO5. The device
// starts it and shows its screen (../../PROTOCOL.md).
package main

import (
	"context"
	"log"
	"os/signal"
	"syscall"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/app"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/host"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/version"
)

func main() {
	env, err := host.FromEnv()
	if err != nil {
		log.Fatal(err)
	}
	log.Printf("buddyplan-echo %s on TECHO5 %s (protocol %d), data in %s", version.Version, env.OSVersion, env.Protocol, env.Data)

	// The device sends SIGTERM when it stops, and kills the app 5 seconds later (REQ-ECH-006).
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, syscall.SIGINT)
	defer stop()

	a, err := app.New(app.Options{Env: env, Version: version.Version})
	if err != nil {
		log.Fatal(err)
	}
	ln, err := host.Listen(env.Socket)
	if err != nil {
		log.Fatal(err)
	}
	if err := a.Run(ctx, ln); err != nil {
		log.Fatal(err)
	}
	log.Print("buddyplan-echo stopped")
}
