package ui

import (
	"image"
	"image/color"
	"math"
)

// The brand fonts have no ✕ or ⌫, so these are drawn.

// Line draws a straight line of width w with round ends, smoothed at the edge.
func (c *Canvas) Line(x0, y0, x1, y1, w float64, col color.RGBA) {
	r := image.Rect(int(math.Min(x0, x1)-w), int(math.Min(y0, y1)-w), int(math.Max(x0, x1)+w)+1, int(math.Max(y0, y1)+w)+1)
	dx, dy := x1-x0, y1-y0
	l2 := dx*dx + dy*dy
	for y := r.Min.Y; y < r.Max.Y; y++ {
		for x := r.Min.X; x < r.Max.X; x++ {
			px, py := float64(x)+0.5, float64(y)+0.5
			t := 0.0
			if l2 > 0 {
				t = math.Max(0, math.Min(1, ((px-x0)*dx+(py-y0)*dy)/l2))
			}
			d := math.Hypot(px-(x0+t*dx), py-(y0+t*dy))
			if cov := w/2 + 0.5 - d; cov > 0 {
				c.blend(x, y, col, math.Min(cov, 1))
			}
		}
	}
}

// Cross draws ✕ centred in r.
func (c *Canvas) Cross(r image.Rectangle, size, w float64, col color.RGBA) {
	cx, cy := float64(r.Min.X+r.Max.X)/2, float64(r.Min.Y+r.Max.Y)/2
	h := size / 2
	c.Line(cx-h, cy-h, cx+h, cy+h, w, col)
	c.Line(cx-h, cy+h, cx+h, cy-h, w, col)
}

// Backspace draws ⌫ centred in r: a key pointing left with a small cross in it.
func (c *Canvas) Backspace(r image.Rectangle, size, w float64, col color.RGBA) {
	cx, cy := float64(r.Min.X+r.Max.X)/2, float64(r.Min.Y+r.Max.Y)/2
	hw, hh := size*0.55, size*0.38
	left, right, tip := cx-hw+size*0.25, cx+hw, cx-hw
	pts := [][2]float64{{tip, cy}, {left, cy - hh}, {right, cy - hh}, {right, cy + hh}, {left, cy + hh}, {tip, cy}}
	for i := 0; i < len(pts)-1; i++ {
		c.Line(pts[i][0], pts[i][1], pts[i+1][0], pts[i+1][1], w, col)
	}
	mx, k := (left+right)/2+size*0.04, size*0.16
	c.Line(mx-k, cy-k, mx+k, cy+k, w, col)
	c.Line(mx-k, cy+k, mx+k, cy-k, w, col)
}
