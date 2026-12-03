package app

import (
	"image"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/host"
)

// Touch thresholds (REQ-ECH-010, REQ-ECH-011).
const (
	TapSlop       = 20  // a down and up closer than this are a tap
	SwipeDistance = 100 // a horizontal swipe travels at least this far
)

// GestureKind is what a touch amounted to.
type GestureKind int

const (
	Tap        GestureKind = iota
	SwipeLeft              // right to left: to the next week
	SwipeRight             // left to right: to the previous week
	SwipeUp                // bottom to top: the next page (REQ-ECH-018)
	SwipeDown              // top to bottom: the previous page
)

// Gesture is a recognised touch; At is where it started.
type Gesture struct {
	Kind GestureKind
	At   image.Point
}

// Recognizer turns the device's touch events into gestures.
type Recognizer struct {
	down        bool
	start, last image.Point
}

// Feed takes one event and gives a gesture when one is complete.
func (r *Recognizer) Feed(e host.Event) (Gesture, bool) {
	p := image.Pt(e.X, e.Y)
	switch e.T {
	case "tap":
		r.down = false
		return Gesture{Tap, p}, true
	case "down":
		r.down, r.start, r.last = true, p, p
	case "move":
		if r.down {
			r.last = p
		}
	case "up":
		if !r.down {
			return Gesture{}, false
		}
		r.down = false
		d := p.Sub(r.start)
		switch {
		case abs(d.X) < TapSlop && abs(d.Y) < TapSlop:
			return Gesture{Tap, r.start}, true
		case abs(d.X) >= SwipeDistance && abs(d.X) > 2*abs(d.Y):
			if d.X < 0 {
				return Gesture{SwipeLeft, r.start}, true
			}
			return Gesture{SwipeRight, r.start}, true
		case abs(d.Y) >= SwipeDistance && abs(d.Y) > 2*abs(d.X):
			if d.Y < 0 {
				return Gesture{SwipeUp, r.start}, true
			}
			return Gesture{SwipeDown, r.start}, true
		}
	}
	return Gesture{}, false
}

func abs(v int) int {
	if v < 0 {
		return -v
	}
	return v
}
