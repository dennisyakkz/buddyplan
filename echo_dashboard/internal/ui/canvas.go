// Package ui draws the app's screens into an RGBA image: rectangles, rounded panels and text in the
// brand fonts, and records where each control is so a tap can find it. It knows nothing about the
// device; the app sends the pixels (../host).
package ui

import (
	_ "embed"
	"image"
	"image/color"
	"image/draw"
	"math"
	"sync"

	"golang.org/x/image/font"
	"golang.org/x/image/font/opentype"
	"golang.org/x/image/math/fixed"
)

// The brand fonts, copied from dashboard_app/app/src/main/res/font.
var (
	//go:embed fonts/plus_jakarta_sans_bold.ttf
	jakartaBold []byte
	//go:embed fonts/inter_regular.ttf
	interRegular []byte
)

// Font is one of the brand fonts.
type Font int

const (
	Regular Font = iota // Inter, for text
	Bold                // Plus Jakarta Sans, for headings and buttons
	Symbols             // Material Symbols Rounded, filled: the task icons (symbols.go)
)

var (
	fontsOnce sync.Once
	fonts     [3]*opentype.Font
	facesMu   sync.Mutex
	faces     = map[faceKey]font.Face{}
)

type faceKey struct {
	f    Font
	size float64
}

func face(f Font, size float64) font.Face {
	fontsOnce.Do(func() {
		for i, b := range [][]byte{interRegular, jakartaBold, symbolsTTF} {
			ft, err := opentype.Parse(b)
			if err != nil {
				panic(err) // embedded: a bad file is a broken build
			}
			fonts[i] = ft
		}
	})
	facesMu.Lock()
	defer facesMu.Unlock()
	k := faceKey{f, size}
	if fc, ok := faces[k]; ok {
		return fc
	}
	fc, err := opentype.NewFace(fonts[f], &opentype.FaceOptions{Size: size, DPI: 72, Hinting: font.HintingFull})
	if err != nil {
		panic(err)
	}
	faces[k] = fc
	return fc
}

// Hit is a control's place on the screen and what a tap on it does. ID names it for tests.
type Hit struct {
	ID     string
	Rect   image.Rectangle
	Action func()
}

// Canvas is one frame being drawn, with the controls drawn on it.
type Canvas struct {
	Img   *image.RGBA
	Hits  []Hit
	Texts []string // what TextIn wrote, in order: for tests
}

// NewCanvas draws into img.
func NewCanvas(img *image.RGBA) *Canvas { return &Canvas{Img: img} }

// Bounds is the whole frame.
func (c *Canvas) Bounds() image.Rectangle { return c.Img.Rect }

// OnTap makes r a control. Later controls lie on top of earlier ones.
func (c *Canvas) OnTap(id string, r image.Rectangle, action func()) {
	c.Hits = append(c.Hits, Hit{ID: id, Rect: r, Action: action})
}

// ClearHits forgets the controls and texts drawn so far, under a popup that takes all taps.
func (c *Canvas) ClearHits() { c.Hits, c.Texts = nil, nil }

// HitAt is the topmost control at p.
func (c *Canvas) HitAt(p image.Point) (Hit, bool) {
	for i := len(c.Hits) - 1; i >= 0; i-- {
		if p.In(c.Hits[i].Rect) {
			return c.Hits[i], true
		}
	}
	return Hit{}, false
}

// Find is the control with id.
func (c *Canvas) Find(id string) (Hit, bool) {
	for i := len(c.Hits) - 1; i >= 0; i-- {
		if c.Hits[i].ID == id {
			return c.Hits[i], true
		}
	}
	return Hit{}, false
}

// Fill paints r opaque, or blends it when col has alpha.
func (c *Canvas) Fill(r image.Rectangle, col color.RGBA) {
	op := draw.Src
	if col.A != 0xff {
		op = draw.Over
		col = premultiply(col)
	}
	draw.Draw(c.Img, r, image.NewUniform(col), image.Point{}, op)
}

// RoundRect paints r with corners of radius rad, smoothed at the edge.
func (c *Canvas) RoundRect(r image.Rectangle, rad int, col color.RGBA) {
	r = r.Intersect(c.Img.Rect)
	rad = min(rad, r.Dx()/2, r.Dy()/2)
	if rad <= 0 {
		c.Fill(r, col)
		return
	}
	c.Fill(image.Rect(r.Min.X, r.Min.Y+rad, r.Max.X, r.Max.Y-rad), col)
	c.Fill(image.Rect(r.Min.X+rad, r.Min.Y, r.Max.X-rad, r.Min.Y+rad), col)
	c.Fill(image.Rect(r.Min.X+rad, r.Max.Y-rad, r.Max.X-rad, r.Max.Y), col)
	fr := float64(rad)
	corners := []struct{ x0, y0, cx, cy int }{
		{r.Min.X, r.Min.Y, r.Min.X + rad, r.Min.Y + rad},
		{r.Max.X - rad, r.Min.Y, r.Max.X - rad, r.Min.Y + rad},
		{r.Min.X, r.Max.Y - rad, r.Min.X + rad, r.Max.Y - rad},
		{r.Max.X - rad, r.Max.Y - rad, r.Max.X - rad, r.Max.Y - rad},
	}
	for _, k := range corners {
		for y := k.y0; y < k.y0+rad; y++ {
			for x := k.x0; x < k.x0+rad; x++ {
				dx := float64(x) + 0.5 - float64(k.cx)
				dy := float64(y) + 0.5 - float64(k.cy)
				cov := fr + 0.5 - math.Hypot(dx, dy)
				if cov <= 0 {
					continue
				}
				c.blend(x, y, col, math.Min(cov, 1))
			}
		}
	}
}

// Circle paints a disc of radius rad around p.
func (c *Canvas) Circle(p image.Point, rad int, col color.RGBA) {
	c.RoundRect(image.Rect(p.X-rad, p.Y-rad, p.X+rad, p.Y+rad), rad, col)
}

// Outline paints a border of width w inside r, with rounded corners.
func (c *Canvas) Outline(r image.Rectangle, rad, w int, border, inside color.RGBA) {
	c.RoundRect(r, rad, border)
	c.RoundRect(r.Inset(w), max(rad-w, 0), inside)
}

func (c *Canvas) blend(x, y int, col color.RGBA, a float64) {
	if !image.Pt(x, y).In(c.Img.Rect) {
		return
	}
	a *= float64(col.A) / 255
	o := c.Img.PixOffset(x, y)
	p := c.Img.Pix[o : o+4]
	p[0] = uint8(float64(p[0])*(1-a) + float64(col.R)*a + 0.5)
	p[1] = uint8(float64(p[1])*(1-a) + float64(col.G)*a + 0.5)
	p[2] = uint8(float64(p[2])*(1-a) + float64(col.B)*a + 0.5)
	p[3] = 0xff
}

func premultiply(c color.RGBA) color.RGBA {
	a := uint32(c.A)
	return color.RGBA{uint8(uint32(c.R) * a / 255), uint8(uint32(c.G) * a / 255), uint8(uint32(c.B) * a / 255), c.A}
}

// TextWidth is the width of s in pixels.
func TextWidth(f Font, size float64, s string) int {
	return font.MeasureString(face(f, size), s).Ceil()
}

// Text draws s with its baseline at y, starting at x, and returns where it ends.
func (c *Canvas) Text(f Font, size float64, x, y int, s string, col color.RGBA) int {
	d := &font.Drawer{Dst: c.Img, Src: image.NewUniform(col), Face: face(f, size), Dot: fixed.P(x, y)}
	d.DrawString(s)
	return d.Dot.X.Ceil()
}

// Align is where text sits in a box.
type Align int

const (
	Left Align = iota
	Center
	Right
)

// TextIn draws s centred vertically in r, aligned horizontally, shortened with "…" to fit.
func (c *Canvas) TextIn(r image.Rectangle, f Font, size float64, al Align, s string, col color.RGBA) {
	s = Fit(f, size, s, r.Dx())
	c.Texts = append(c.Texts, s)
	m := face(f, size).Metrics()
	asc, desc := m.Ascent.Ceil(), m.Descent.Ceil()
	y := r.Min.Y + (r.Dy()+asc-desc)/2
	x := r.Min.X
	switch al {
	case Center:
		x += (r.Dx() - TextWidth(f, size, s)) / 2
	case Right:
		x = r.Max.X - TextWidth(f, size, s)
	}
	c.Text(f, size, x, y, s, col)
}

// Fit shortens s with "…" until it is at most w pixels wide.
func Fit(f Font, size float64, s string, w int) string {
	if TextWidth(f, size, s) <= w {
		return s
	}
	rs := []rune(s)
	for len(rs) > 0 {
		rs = rs[:len(rs)-1]
		if t := string(rs) + "…"; TextWidth(f, size, t) <= w {
			return t
		}
	}
	return ""
}
