package ui

import (
	"bytes"
	_ "embed"
	"image"
	"image/color"
	"image/draw"
	"image/png"
	"math"
	"strconv"
	"strings"
	"sync"

	xdraw "golang.org/x/image/draw"
	"golang.org/x/image/font"
	"golang.org/x/image/math/fixed"
)

// The task icons (REQ-ECH-017), made by tools/gen_icons.py.
var (
	//go:embed icons/symbols.ttf
	symbolsTTF []byte
	//go:embed icons/kliko-gft.png
	klikoGFT []byte
	//go:embed icons/kliko-papier.png
	klikoPapier []byte
	//go:embed icons/kliko-pmd.png
	klikoPMD []byte
	//go:embed icons/kliko-restafval.png
	klikoRestafval []byte
)

// DefaultIcon is drawn for a task without an icon or with one the app doesn't have.
const DefaultIcon = "md:check_circle"

// legacyIcons are the tablet's names for icons stored before the icon list (MaterialIconHelper).
var legacyIcons = map[string]string{
	"toothbrush": "md:dentistry", "shower": "md:shower", "food": "md:restaurant", "home": "md:home",
	"book": "md:menu_book", "music": "md:music_note", "walk": "md:directions_walk",
	"clothes": "md:checkroom", "water": "md:water_drop", "bed": "md:bed", "check": DefaultIcon,
	"default": DefaultIcon, "fas:trash": "custom:kliko-restafval", "fas:circle-check": DefaultIcon,
}

// NormalizeIcon turns a task's icon as stored into "md:<name>" or "custom:<name>", as the tablet does.
func NormalizeIcon(id string) string {
	raw := strings.TrimSpace(id)
	switch {
	case raw == "":
		return DefaultIcon
	case strings.HasPrefix(raw, "md:"), strings.HasPrefix(raw, "custom:"):
		return raw
	}
	if v, ok := legacyIcons[raw]; ok {
		return v
	}
	return DefaultIcon
}

var (
	klikoOnce sync.Once
	kliko     map[string]image.Image
)

func klikoImage(name string) (image.Image, bool) {
	klikoOnce.Do(func() {
		kliko = map[string]image.Image{}
		for n, b := range map[string][]byte{
			"kliko-gft": klikoGFT, "kliko-papier": klikoPapier, "kliko-pmd": klikoPMD, "kliko-restafval": klikoRestafval,
		} {
			img, err := png.Decode(bytes.NewReader(b))
			if err != nil {
				panic(err) // embedded: a bad file is a broken build
			}
			kliko[n] = img
		}
	})
	img, ok := kliko[name]
	return img, ok
}

// Icon draws a task's icon in a square of size around center: a Material Symbol in col, or a waste bin
// in its own colours. An unknown custom icon is a bin (the tablet's "delete"), an unknown symbol the
// default icon.
func (c *Canvas) Icon(id string, center image.Point, size int, col color.RGBA) {
	n := NormalizeIcon(id)
	if name, ok := strings.CutPrefix(n, "custom:"); ok {
		if img, ok := klikoImage(name); ok {
			r := image.Rect(center.X-size/2, center.Y-size/2, center.X-size/2+size, center.Y-size/2+size)
			xdraw.CatmullRom.Scale(c.Img, r, img, img.Bounds(), draw.Over, nil)
			return
		}
		c.Symbol("delete", center, size, col)
		return
	}
	name := strings.TrimPrefix(n, "md:")
	if _, ok := symbolPoints[name]; !ok {
		name = strings.TrimPrefix(DefaultIcon, "md:")
	}
	c.Symbol(name, center, size, col)
}

// Symbol draws the Material Symbol name, size pixels high, centred on center.
func (c *Canvas) Symbol(name string, center image.Point, size int, col color.RGBA) {
	r, ok := symbolPoints[name]
	if !ok {
		return
	}
	f := face(Symbols, float64(size))
	s := string(r)
	b, _ := font.BoundString(f, s)
	w, h := (b.Max.X - b.Min.X).Ceil(), (b.Max.Y - b.Min.Y).Ceil()
	x := center.X - w/2 - b.Min.X.Floor()
	y := center.Y - h/2 - b.Min.Y.Floor()
	d := &font.Drawer{Dst: c.Img, Src: image.NewUniform(col), Face: f, Dot: fixed.P(x, y)}
	d.DrawString(s)
}

// Clock draws the day view's analogue clock (dashboard_app's AnalogClockView) at "H:MM"; only the face
// for another value.
func (c *Canvas) Clock(center image.Point, radius int, at string, th Theme) {
	cx, cy, rad := float64(center.X), float64(center.Y), float64(radius)
	c.Circle(center, radius, th.TextMuted)
	c.Circle(center, radius-2, th.CalCell)
	size := math.Round(rad * 0.28)
	for h := 1; h <= 12; h++ {
		a := float64(h)*math.Pi/6 - math.Pi/2
		cos, sin := math.Cos(a), math.Sin(a)
		c.Line(cx+cos*rad*0.82, cy+sin*rad*0.82, cx+cos*rad*0.94, cy+sin*rad*0.94, 2, th.Text)
		n := strconv.Itoa(h)
		nx, ny := cx+cos*rad*0.62, cy+sin*rad*0.62
		m := face(Regular, size).Metrics()
		c.Text(Regular, size, int(nx)-TextWidth(Regular, size, n)/2, int(ny)+(m.Ascent.Ceil()-m.Descent.Ceil())/2, n, th.Text)
	}
	hour, minute, ok := clockTime(at)
	if !ok {
		return
	}
	ha := (float64(hour%12)*30 + float64(minute)*0.5 - 90) * math.Pi / 180
	ma := (float64(minute)*6 - 90) * math.Pi / 180
	c.Line(cx, cy, cx+math.Cos(ha)*rad*0.38, cy+math.Sin(ha)*rad*0.38, 4, th.Text)
	c.Line(cx, cy, cx+math.Cos(ma)*rad*0.56, cy+math.Sin(ma)*rad*0.56, 2.5, th.Text)
	c.Circle(center, 3, th.Text)
}

func clockTime(s string) (h, m int, ok bool) {
	hs, ms, found := strings.Cut(strings.TrimSpace(s), ":")
	if !found {
		return 0, 0, false
	}
	h, err1 := strconv.Atoi(hs)
	m, err2 := strconv.Atoi(ms)
	return h, m, err1 == nil && err2 == nil && h >= 0 && h <= 23 && m >= 0 && m <= 59
}

// Wrap breaks s into lines of at most w pixels, at spaces where it can, and gives at most max lines,
// the last shortened with "…" when text is left over.
func Wrap(f Font, size float64, s string, w, max int) []string {
	var lines []string
	words := strings.Fields(s)
	for len(words) > 0 && len(lines) < max {
		line := words[0]
		words = words[1:]
		for len(words) > 0 && TextWidth(f, size, line+" "+words[0]) <= w {
			line += " " + words[0]
			words = words[1:]
		}
		lines = append(lines, line)
	}
	if len(lines) == 0 {
		return nil
	}
	last := lines[len(lines)-1]
	if len(words) > 0 {
		last = strings.TrimRight(Fit(f, size, last+" "+strings.Join(words, " "), w), " ")
	}
	lines[len(lines)-1] = Fit(f, size, last, w)
	for i := range lines[:len(lines)-1] {
		lines[i] = Fit(f, size, lines[i], w) // a single word wider than w
	}
	return lines
}

// LineHeight is the distance between lines of text of size.
func LineHeight(f Font, size float64) int { return face(f, size).Metrics().Height.Ceil() }
