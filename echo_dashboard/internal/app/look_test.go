package app

import (
	"testing"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/host"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/store"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/ui"
)

func background(r *running) func() bool {
	return func() bool { return r.app.shown != nil && r.app.shown.RGBAAt(600, 790) == darkBackground }
}

// VER-ECH-051 (REQ-ECH-051): from protocol 6 the app draws in the look of the hello and follows each
// look message; an unknown look is light; the app's own dark mode setting no longer counts.
func TestFollowsTheDevicesLook(t *testing.T) {
	r := start(t, &store.Settings{DarkMode: true, DeviceID: "d"})
	hello := show8
	hello.Protocol, hello.Look = 6, "light"
	d := dial(t, r.socket, hello)
	d.next()
	r.eventually(t, "light from the hello", func() bool {
		return r.app.shown != nil && r.app.shown.RGBAAt(600, 790) == ui.Light.Background
	})

	d.send(host.Event{T: "look", Mode: "dark"})
	r.eventually(t, "dark after the look message", background(r))

	d.send(host.Event{T: "look", Mode: "sepia"})
	r.eventually(t, "an unknown look is light", func() bool {
		return r.app.shown != nil && r.app.shown.RGBAAt(600, 790) == ui.Light.Background
	})
	if !r.settingsOnDisk(t).DarkMode {
		t.Error("the app's own setting was changed")
	}
}

// VER-ECH-051 (REQ-ECH-051): from protocol 6 'Systeem' has no 'Donkere modus' switch (TestDarkMode
// shows it is there before protocol 6).
func TestNoDarkModeSwitchFromProtocol6(t *testing.T) {
	r := start(t, nil)
	hello := show8
	hello.Protocol, hello.Look = 6, "dark"
	d := dial(t, r.socket, hello)
	d.next()
	d.tap(r.hit(t, "tab:Systeem"))
	r.onLoop(func() {})
	r.onLoop(func() {
		if _, ok := r.app.canvas.Find("dark"); ok {
			t.Error("dark mode switch under protocol 6")
		}
	})
}
