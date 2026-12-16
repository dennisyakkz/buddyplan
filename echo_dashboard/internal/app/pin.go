package app

import (
	"image"
	"strconv"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/ui"
)

// PinLength is the number of digits of the settings PIN (REQ-DSH-011).
const PinLength = 4

// pinPad asks for the PIN on a keypad the app draws itself (REQ-ECH-014): four dots, no digits.
type pinPad struct {
	title    string
	entered  string
	err      string
	check    func(pin string) (ok bool, errText string)
	onCancel func()
}

func (p *pinPad) press(d string) {
	if len(p.entered) >= PinLength {
		return
	}
	p.entered += d
	p.err = ""
	if len(p.entered) == PinLength {
		pin := p.entered
		p.entered = ""
		if ok, msg := p.check(pin); !ok {
			p.err = msg
		}
	}
}

func (p *pinPad) backspace() {
	if n := len(p.entered); n > 0 {
		p.entered = p.entered[:n-1]
	}
}

// MinPinKey is the smallest a PIN key may be, on the Echo Show 5 (REQ-ECH-019).
const MinPinKey = 64

// draw puts the keypad in a panel over the screen; it takes all taps. On a low screen the title and
// the dots go beside the keys instead of above them (REQ-ECH-019).
func (p *pinPad) draw(c *ui.Canvas, th ui.Theme) {
	c.ClearHits()
	b := c.Bounds()
	c.Fill(b, th.Overlay)
	const pad = 40
	key, gap := 96, 16
	beside := compact(b)
	var panel, info image.Rectangle // info: the title, the dots and the error
	var top, left int               // the first key
	if beside {
		gap = 12
		h := b.Dy() - 2*16
		key = min(96, (h-2*24-3*gap)/4)
		keysW := 3*key + 2*gap
		const infoW = 280
		w := pad + infoW + 24 + keysW + pad
		panel = image.Rect((b.Dx()-w)/2, (b.Dy()-h)/2, (b.Dx()+w)/2, (b.Dy()+h)/2)
		info = image.Rect(panel.Min.X+pad, panel.Min.Y, panel.Min.X+pad+infoW, panel.Max.Y)
		left = info.Max.X + 24
		top = panel.Min.Y + (h-(4*key+3*gap))/2
	} else {
		w := 3*key + 2*gap + 2*pad
		h := 640
		panel = image.Rect((b.Dx()-w)/2, (b.Dy()-h)/2, (b.Dx()+w)/2, (b.Dy()+h)/2)
		info = image.Rect(panel.Min.X, panel.Min.Y+24, panel.Max.X, panel.Min.Y+170)
		left = panel.Min.X + pad
		top = panel.Min.Y + 170
	}
	c.RoundRect(panel, 20, th.Panel)

	// The title, the dots below it and the error below those, centred in info.
	titleY := info.Min.Y
	if beside {
		titleY = info.Min.Y + info.Dy()/2 - 86
	}
	c.TextIn(image.Rect(info.Min.X, titleY, info.Max.X, titleY+48), ui.Bold, ui.TitleSize, ui.Center, p.title, th.Text)
	cy := titleY + 86
	mid := info.Min.X + info.Dx()/2
	for i := range PinLength {
		col := th.ControlBorder
		if i < len(p.entered) {
			col = th.Primary
		}
		c.Circle(image.Pt(mid+(i*2-PinLength+1)*24, cy), 10, col)
	}
	if p.err != "" {
		er := image.Rect(info.Min.X, cy+18, info.Max.X, cy+50)
		if beside {
			lh := ui.LineHeight(ui.Regular, ui.LabelSize)
			for j, l := range ui.Wrap(ui.Regular, ui.LabelSize, p.err, info.Dx(), 3) {
				c.TextIn(image.Rect(info.Min.X, cy+24+j*lh, info.Max.X, cy+24+(j+1)*lh), ui.Regular, ui.LabelSize, ui.Center, l, th.Error)
			}
		} else {
			c.TextIn(er, ui.Regular, ui.LabelSize, ui.Center, p.err, th.Error)
		}
	}

	labels := []string{"1", "2", "3", "4", "5", "6", "7", "8", "9", "⌫", "0", "✕"}
	for i, l := range labels {
		col, row := i%3, i/3
		x, y := left+col*(key+gap), top+row*(key+gap)
		r := image.Rect(x, y, x+key, y+key)
		bg, fg := th.Background, th.Text
		if l == "✕" {
			fg = th.Error
		}
		c.RoundRect(r, ui.Radius, bg)
		switch l {
		case "⌫":
			c.Backspace(r, 40, 3, fg)
		case "✕":
			c.Cross(r, 26, 4, fg)
		default:
			c.TextIn(r, ui.Bold, 36, ui.Center, l, fg)
		}
		var act func()
		switch l {
		case "⌫":
			act = p.backspace
		case "✕":
			act = p.onCancel
		default:
			d := l
			act = func() { p.press(d) }
		}
		c.OnTap("pin:"+l, r, act)
	}
}

// validPin is four digits.
func validPin(s string) bool {
	if len(s) != PinLength {
		return false
	}
	_, err := strconv.Atoi(s)
	return err == nil && s[0] != '-' && s[0] != '+'
}
