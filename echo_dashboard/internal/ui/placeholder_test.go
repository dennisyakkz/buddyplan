package ui

import (
	"image"
	"testing"
)

// The placeholder draws at both Shows' sizes, and draws something.
func TestPlaceholderDraws(t *testing.T) {
	for _, size := range []image.Point{{1280, 800}, {960, 480}} {
		img := image.NewRGBA(image.Rectangle{Max: size})
		Placeholder(img, "0.0.0", "v0.0.0-dev")
		if img.RGBAAt(1, 1) != teal {
			t.Errorf("%v: no header", size)
		}
		if img.RGBAAt(size.X-1, size.Y-1) != offWhite {
			t.Errorf("%v: no background", size)
		}
	}
}
