package app

import (
	"image"
	"testing"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/host"
)

func feed(r *Recognizer, evs ...host.Event) (Gesture, bool) {
	var g Gesture
	var ok bool
	for _, e := range evs {
		g, ok = r.Feed(e)
	}
	return g, ok
}

func ev(t string, x, y int) host.Event { return host.Event{T: t, X: x, Y: y} }

// VER-ECH-010 (REQ-ECH-010)
func TestTapRecognition(t *testing.T) {
	var r Recognizer
	if g, ok := feed(&r, ev("tap", 5, 6)); !ok || g.Kind != Tap || g.At != image.Pt(5, 6) {
		t.Errorf("tap: %v %v", g, ok)
	}
	if g, ok := feed(&r, ev("down", 100, 100), ev("move", 105, 104), ev("up", 110, 100)); !ok || g.Kind != Tap || g.At != image.Pt(100, 100) {
		t.Errorf("down/up 10 px apart: %v %v", g, ok)
	}
	if _, ok := feed(&r, ev("down", 100, 100), ev("up", 130, 100)); ok {
		t.Error("down/up 30 px apart is a gesture")
	}
	if _, ok := feed(&r, ev("up", 100, 100)); ok {
		t.Error("an up without down is a gesture")
	}
}

// VER-ECH-011 (REQ-ECH-011)
func TestSwipeRecognition(t *testing.T) {
	var r Recognizer
	if g, ok := feed(&r, ev("down", 600, 400), ev("move", 520, 405), ev("up", 450, 410)); !ok || g.Kind != SwipeLeft {
		t.Errorf("right to left: %v %v", g, ok)
	}
	if g, ok := feed(&r, ev("down", 400, 400), ev("up", 550, 390)); !ok || g.Kind != SwipeRight {
		t.Errorf("left to right: %v %v", g, ok)
	}
	if _, ok := feed(&r, ev("down", 400, 400), ev("up", 450, 400)); ok {
		t.Error("50 px is a swipe")
	}
	if _, ok := feed(&r, ev("down", 400, 200), ev("up", 520, 380)); ok {
		t.Error("a diagonal move is a swipe")
	}
	// VER-ECH-118 (REQ-ECH-018): up and down turn pages.
	if g, ok := feed(&r, ev("down", 150, 600), ev("move", 155, 500), ev("up", 160, 300)); !ok || g.Kind != SwipeUp {
		t.Errorf("bottom to top: %v %v", g, ok)
	}
	if g, ok := feed(&r, ev("down", 150, 300), ev("up", 140, 450)); !ok || g.Kind != SwipeDown {
		t.Errorf("top to bottom: %v %v", g, ok)
	}
}

// VER-ECH-013 (REQ-ECH-013)
func TestTypingWithTheDevicesKeyboard(t *testing.T) {
	var ed editor
	url := &TextInput{Label: "Server URL", Kind: "url", Value: "http://oud"}
	f := ed.begin(url)
	if !f.Up || f.Kind != "url" || f.Value != "http://oud" || f.Label != "Server URL" {
		t.Errorf("field %+v", f)
	}
	for _, e := range []host.Event{{T: "key", K: "Backspace"}, {T: "text", S: "é"}, {T: "key", K: "Enter"}} {
		ed.key(e)
	}
	if url.Value != "http://oud" {
		t.Error("value changed before done")
	}
	if !ed.key(host.Event{T: "key", K: "done"}) || url.Value != "http://oué" || ed.active() {
		t.Errorf("after Enter and done: %q", url.Value)
	}

	// Cancel: done without Enter keeps the field.
	ed.begin(url)
	ed.key(host.Event{T: "text", S: "x"})
	ed.key(host.Event{T: "key", K: "done"})
	if url.Value != "http://oué" {
		t.Errorf("after cancel: %q", url.Value)
	}

	// A password starts empty on the keyboard.
	pw := &TextInput{Label: "Wachtwoord", Kind: "password", Value: "geheim"}
	if f := ed.begin(pw); f.Value != "" {
		t.Errorf("password sent: %q", f.Value)
	}
	ed.key(host.Event{T: "text", S: "nieuw"})
	ed.key(host.Event{T: "key", K: "Enter"})
	ed.key(host.Event{T: "key", K: "done"})
	if pw.Value != "nieuw" {
		t.Errorf("password %q", pw.Value)
	}
}
