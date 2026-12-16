package ui

import (
	"image/color"
	"math"
)

// Theme is the brand's colours for light or dark mode: the palette of REQ-DSH-045, shared with the TECHO5
// OS (REQ-ECH-050) and listed in brand/brandbook.md. Every pair the app draws meets REQ-DSH-044
// (theme_test.go). A change to these values is agreed with the OS side first.
type Theme struct {
	Dark bool

	Background    color.RGBA // app background
	Panel         color.RGBA // cards, popups, fields
	Text          color.RGBA // text and titles, also of a done task
	TextMuted     color.RGBA // labels, secondary text, placeholders
	Border        color.RGBA // dividers, the fill of an off switch and of a disabled button
	ControlBorder color.RGBA // outline of a field and of an off switch, empty page dots
	Header        color.RGBA // header bar, with OnHeader text
	HeaderButton  color.RGBA // buttons in a header bar, with OnHeader text
	OnHeader      color.RGBA // text and icons on the header, always white
	Primary       color.RGBA // primary buttons, switches that are on, selection, focus
	OnPrimary     color.RGBA // label on Primary and Pressed
	Pressed       color.RGBA
	Link          color.RGBA // teal text, such as a secondary button's label
	Overlay       color.RGBA // behind a popup, drawn opaque over a dimmed copy of the screen
	Error         color.RGBA // error text, and the fill of a danger button with OnError text
	OnError       color.RGBA
	Success       color.RGBA
	AccentText    color.RGBA // coral as text
	AccentFill    color.RGBA // coral without text

	// The dashboard's tiles and week calendar.
	Tile, TileBorder, TileDone                            color.RGBA
	CalHeader, CalTodayHeader, CalTodayText, CalTodayCell color.RGBA
	CalName, CalCell, CalBorder, Divider                  color.RGBA
}

func hex(v uint32) color.RGBA { return color.RGBA{uint8(v >> 16), uint8(v >> 8), uint8(v), 0xff} }

// Light is the light theme.
var Light = Theme{
	Background: hex(0xF7FAFC), Panel: hex(0xFFFFFF), Text: hex(0x2D3748), TextMuted: hex(0x5A6A7E),
	Border: hex(0xE2E8F0), ControlBorder: hex(0x7B8BA0),
	Header: hex(0x2C6A6B), HeaderButton: hex(0x1F4A4B), OnHeader: hex(0xFFFFFF),
	Primary: hex(0x2C6A6B), OnPrimary: hex(0xFFFFFF), Pressed: hex(0x1F4A4B), Link: hex(0x2C6A6B),
	Overlay: color.RGBA{0, 0, 0, 0xcc}, Error: hex(0xC53030), OnError: hex(0xFFFFFF), Success: hex(0x276749),
	AccentText: hex(0xB5533F), AccentFill: hex(0xD8745E),
	Tile: hex(0xFFFFFF), TileBorder: hex(0xE2E8F0), TileDone: hex(0xEDF2F7),
	CalHeader: hex(0xEDF2F7), CalTodayHeader: hex(0x2C6A6B), CalTodayText: hex(0xFFFFFF), CalTodayCell: hex(0xE6FFFA),
	CalName: hex(0xEDF2F7), CalCell: hex(0xFFFFFF), CalBorder: hex(0xE2E8F0), Divider: hex(0xE2E8F0),
}

// Dark is the dark theme. The header stays dark teal; buttons, switches and the selection are a lighter
// teal with dark labels, since the brand teal cannot be seen on the dark fills.
var Dark = Theme{
	Dark:       true,
	Background: hex(0x1A202C), Panel: hex(0x2D3748), Text: hex(0xEDF2F7), TextMuted: hex(0xA0AEC0),
	Border: hex(0x4A5568), ControlBorder: hex(0x8090A6),
	Header: hex(0x1F4A4B), HeaderButton: hex(0x2C6A6B), OnHeader: hex(0xFFFFFF),
	Primary: hex(0x4FB3B3), OnPrimary: hex(0x1A202C), Pressed: hex(0x3D9A9A), Link: hex(0x4FB3B3),
	Overlay: color.RGBA{0, 0, 0, 0xe6}, Error: hex(0xFC8181), OnError: hex(0x1A202C), Success: hex(0x68D391),
	AccentText: hex(0xE8957F), AccentFill: hex(0xD8745E),
	Tile: hex(0x2D3748), TileBorder: hex(0x4A5568), TileDone: hex(0x4A5568),
	CalHeader: hex(0x2D3748), CalTodayHeader: hex(0x234E52), CalTodayText: hex(0xE6FFFA), CalTodayCell: hex(0x234E52),
	CalName: hex(0x4A5568), CalCell: hex(0x2D3748), CalBorder: hex(0x4A5568), Divider: hex(0x4A5568),
}

// For gives the theme of dark mode on or off.
func For(dark bool) Theme {
	if dark {
		return Dark
	}
	return Light
}

// Contrast is the WCAG 2.x contrast ratio of two opaque colours (REQ-DSH-044).
func Contrast(a, b color.RGBA) float64 {
	la, lb := luminance(a), luminance(b)
	if la < lb {
		la, lb = lb, la
	}
	return (la + 0.05) / (lb + 0.05)
}

func luminance(c color.RGBA) float64 {
	ch := func(v uint8) float64 {
		x := float64(v) / 255
		if x <= 0.04045 {
			return x / 12.92
		}
		return math.Pow((x+0.055)/1.055, 2.4)
	}
	return 0.2126*ch(c.R) + 0.7152*ch(c.G) + 0.0722*ch(c.B)
}
