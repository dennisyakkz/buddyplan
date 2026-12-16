package ui

import (
	"image"
	"strings"
)

// Sizes for the Echo Show 8's 1280×800 at arm's length.
const (
	Margin     = 32 // keeps controls clear of the OS's edges (REQ-ECH-012: at least 20)
	HeaderH    = 88 // its buttons stay 20 px clear of the top edge (REQ-ECH-012)
	ButtonH    = 64
	FieldH     = 64
	Radius     = 12
	TextSize   = 24
	LabelSize  = 20
	TitleSize  = 30
	ButtonSize = 24
)

// Header draws the teal bar with a title and returns the area below it.
func (c *Canvas) Header(th Theme, title string) image.Rectangle {
	b := c.Bounds()
	bar := image.Rect(b.Min.X, b.Min.Y, b.Max.X, b.Min.Y+HeaderH)
	c.Fill(bar, th.Header)
	c.TextIn(image.Rect(bar.Min.X+Margin, bar.Min.Y, bar.Max.X-Margin, bar.Max.Y), Bold, TitleSize, Left, title, th.OnHeader)
	return image.Rect(b.Min.X, bar.Max.Y, b.Max.X, b.Max.Y)
}

// HeaderButton puts a button in the header bar, right-aligned at right, and returns its left edge.
func (c *Canvas) HeaderButton(th Theme, id string, right int, label string, action func()) int {
	w := TextWidth(Bold, ButtonSize, label) + 2*24
	r := image.Rect(right-w, 24, right, HeaderH-16)
	c.RoundRect(r, Radius, th.HeaderButton)
	c.TextIn(r, Bold, ButtonSize, Center, label, th.OnHeader)
	c.OnTap(id, r, action)
	return r.Min.X
}

// CloseButton puts ✕ in the header bar, right-aligned at right.
func (c *Canvas) CloseButton(th Theme, id string, right int, action func()) {
	r := image.Rect(right-72, 24, right, HeaderH-16)
	c.RoundRect(r, Radius, th.HeaderButton)
	c.Cross(r, 18, 3, th.OnHeader)
	c.OnTap(id, r, action)
}

// Button draws a button; a disabled one is drawn muted and takes no taps.
func (c *Canvas) Button(th Theme, id string, r image.Rectangle, label string, primary, enabled bool, action func()) {
	bg, fg := th.Primary, th.OnPrimary
	if !primary {
		bg, fg = th.Panel, th.Link
		c.Outline(r, Radius, 2, th.Primary, bg)
	} else {
		c.RoundRect(r, Radius, bg)
	}
	if !enabled {
		c.RoundRect(r, Radius, th.Border)
		fg = th.TextMuted
	}
	c.TextIn(r.Inset(8), Bold, ButtonSize, Center, label, fg)
	if enabled {
		c.OnTap(id, r, action)
	}
}

// Switch draws an on/off switch in r (about 80×44) and makes the whole row a control.
func (c *Canvas) Switch(th Theme, id string, row, r image.Rectangle, on bool, action func()) {
	// REQ-DSH-044: off, a light track with a ControlBorder outline and a muted knob; on, Primary with an
	// OnPrimary knob. The knob's side shows the state as well as the colour.
	knob, knobCol := r.Min.X+r.Dy()/2, th.TextMuted
	if on {
		knob, knobCol = r.Max.X-r.Dy()/2, th.OnPrimary
		c.RoundRect(r, r.Dy()/2, th.Primary)
	} else {
		c.Outline(r, r.Dy()/2, 2, th.ControlBorder, th.Border)
	}
	c.Circle(image.Pt(knob, r.Min.Y+r.Dy()/2), r.Dy()/2-6, knobCol)
	c.OnTap(id, row, action)
}

// Field draws a labelled text field: the label above, the value (or the placeholder, muted) in a box.
// A password shows dots.
func (c *Canvas) Field(th Theme, id string, r image.Rectangle, label, value, placeholder string, password bool, action func()) {
	c.TextIn(image.Rect(r.Min.X, r.Min.Y, r.Max.X, r.Min.Y+30), Regular, LabelSize, Left, label, th.TextMuted)
	box := image.Rect(r.Min.X, r.Min.Y+34, r.Max.X, r.Min.Y+34+FieldH)
	c.Outline(box, Radius, 2, th.ControlBorder, th.Panel)
	text, col := value, th.Text
	if password {
		text = strings.Repeat("•", len([]rune(value)))
	}
	if value == "" {
		text, col = placeholder, th.TextMuted
	}
	c.TextIn(box.Inset(16), Regular, TextSize, Left, text, col)
	c.OnTap(id, box, action)
}

// FieldHeight is the height Field takes, label included.
const FieldHeight = 34 + FieldH
