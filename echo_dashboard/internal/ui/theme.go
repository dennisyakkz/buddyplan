package ui

import "image/color"

// Theme is the brand's colours for light or dark mode (brand/brandbook.md, mirrored from
// dashboard_app/app/src/main/res/values{,-night}/colors.xml).
type Theme struct {
	Dark bool

	Background color.RGBA // app background
	Panel      color.RGBA // cards, popups, fields
	Text       color.RGBA
	TextMuted  color.RGBA
	Border     color.RGBA
	Header     color.RGBA // header bar; its text is always white
	Primary    color.RGBA // primary buttons, switches that are on, focus
	Pressed    color.RGBA
	Overlay    color.RGBA // behind a popup, drawn opaque over a dimmed copy of the screen
	OnPrimary  color.RGBA
	Error      color.RGBA
	Success    color.RGBA
	Coral      color.RGBA

	// The dashboard's tiles and week calendar, from dashboard_app's colors.xml.
	Tile, TileBorder, TileDone, TextDone                  color.RGBA
	CalHeader, CalTodayHeader, CalTodayText, CalTodayCell color.RGBA
	CalName, CalCell, CalBorder, Divider                  color.RGBA
}

func hex(v uint32) color.RGBA { return color.RGBA{uint8(v >> 16), uint8(v >> 8), uint8(v), 0xff} }

// Light is the light theme.
var Light = Theme{
	Background: hex(0xF7FAFC), Panel: hex(0xFFFFFF), Text: hex(0x2D3748), TextMuted: hex(0x718096),
	Border: hex(0xE2E8F0), Header: hex(0x2C6A6B), Primary: hex(0x2C6A6B), Pressed: hex(0x1F4A4B),
	Overlay: color.RGBA{0, 0, 0, 0xcc}, OnPrimary: hex(0xFFFFFF), Error: hex(0xE53E3E), Success: hex(0x43A047),
	Coral: hex(0xD8745E),
	Tile:  hex(0xFFFFFF), TileBorder: hex(0xE2E8F0), TileDone: hex(0xEDF2F7), TextDone: hex(0x9E9E9E),
	CalHeader: hex(0xEDF2F7), CalTodayHeader: hex(0x2C6A6B), CalTodayText: hex(0xFFFFFF), CalTodayCell: hex(0xE6FFFA),
	CalName: hex(0xEDF2F7), CalCell: hex(0xFFFFFF), CalBorder: hex(0xE2E8F0), Divider: hex(0xE2E8F0),
}

// Dark is the dark theme.
var Dark = Theme{
	Dark:       true,
	Background: hex(0x1A202C), Panel: hex(0x2D3748), Text: hex(0xEDF2F7), TextMuted: hex(0xA0AEC0),
	Border: hex(0x4A5568), Header: hex(0x1F4A4B), Primary: hex(0x2C6A6B), Pressed: hex(0x1F4A4B),
	Overlay: color.RGBA{0, 0, 0, 0xe6}, OnPrimary: hex(0xFFFFFF), Error: hex(0xFC8181), Success: hex(0x68D391),
	Coral: hex(0xD8745E),
	Tile:  hex(0x2D3748), TileBorder: hex(0x4A5568), TileDone: hex(0x4A5568), TextDone: hex(0x718096),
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
