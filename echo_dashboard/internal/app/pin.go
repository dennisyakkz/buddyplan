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

// draw puts the keypad in a panel over the screen; it takes all taps.
func (p *pinPad) draw(c *ui.Canvas, th ui.Theme) {
	c.ClearHits()
	b := c.Bounds()
	c.Fill(b, th.Overlay)
	const key, gap = 96, 16
	w := 3*key + 2*gap + 2*40
	h := 640
	panel := image.Rect((b.Dx()-w)/2, (b.Dy()-h)/2, (b.Dx()+w)/2, (b.Dy()+h)/2)
	c.RoundRect(panel, 20, th.Panel)
	c.TextIn(image.Rect(panel.Min.X, panel.Min.Y+24, panel.Max.X, panel.Min.Y+72), ui.Bold, ui.TitleSize, ui.Center, p.title, th.Text)

	cy := panel.Min.Y + 110
	for i := range PinLength {
		x := panel.Min.X + w/2 + (i*2-PinLength+1)*24
		col := th.ControlBorder
		if i < len(p.entered) {
			col = th.Primary
		}
		c.Circle(image.Pt(x, cy), 10, col)
	}
	if p.err != "" {
		c.TextIn(image.Rect(panel.Min.X, cy+18, panel.Max.X, cy+50), ui.Regular, ui.LabelSize, ui.Center, p.err, th.Error)
	}

	labels := []string{"1", "2", "3", "4", "5", "6", "7", "8", "9", "⌫", "0", "✕"}
	top := cy + 60
	for i, l := range labels {
		col, row := i%3, i/3
		r := image.Rect(panel.Min.X+40+col*(key+gap), top+row*(key+gap), panel.Min.X+40+col*(key+gap)+key, top+row*(key+gap)+key)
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
