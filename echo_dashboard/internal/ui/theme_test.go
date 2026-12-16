package ui

import (
	"fmt"
	"image/color"
	"testing"
)

// VER-ECH-050 (REQ-ECH-050, REQ-DSH-044, REQ-DSH-045): the themes have the shared palette, and every pair
// of colours the app draws is readable.

func h(c color.RGBA) string { return fmt.Sprintf("#%02X%02X%02X", c.R, c.G, c.B) }

func TestPaletteValues(t *testing.T) {
	// REQ-DSH-045, light then dark
	want := map[string][2]string{
		"background": {"#F7FAFC", "#1A202C"}, "panel": {"#FFFFFF", "#2D3748"},
		"text": {"#2D3748", "#EDF2F7"}, "text_muted": {"#5A6A7E", "#A0AEC0"},
		"border": {"#E2E8F0", "#4A5568"}, "control_border": {"#7B8BA0", "#8090A6"},
		"header": {"#2C6A6B", "#1F4A4B"}, "header_button": {"#1F4A4B", "#2C6A6B"},
		"on_header": {"#FFFFFF", "#FFFFFF"},
		"primary":   {"#2C6A6B", "#4FB3B3"}, "on_primary": {"#FFFFFF", "#1A202C"},
		"pressed": {"#1F4A4B", "#3D9A9A"}, "link": {"#2C6A6B", "#4FB3B3"},
		"error": {"#C53030", "#FC8181"}, "on_error": {"#FFFFFF", "#1A202C"},
		"success":     {"#276749", "#68D391"},
		"accent_text": {"#B5533F", "#E8957F"}, "accent_fill": {"#D8745E", "#D8745E"},
		"tile_done":  {"#EDF2F7", "#4A5568"},
		"cal_header": {"#EDF2F7", "#2D3748"}, "cal_name": {"#EDF2F7", "#4A5568"},
		"cal_today_header": {"#2C6A6B", "#234E52"}, "cal_today_text": {"#FFFFFF", "#E6FFFA"},
		"cal_today_cell": {"#E6FFFA", "#234E52"},
	}
	for i, th := range []Theme{Light, Dark} {
		got := map[string]color.RGBA{
			"background": th.Background, "panel": th.Panel, "text": th.Text, "text_muted": th.TextMuted,
			"border": th.Border, "control_border": th.ControlBorder, "header": th.Header,
			"header_button": th.HeaderButton, "on_header": th.OnHeader, "primary": th.Primary,
			"on_primary": th.OnPrimary, "pressed": th.Pressed, "link": th.Link, "error": th.Error,
			"on_error": th.OnError, "success": th.Success, "accent_text": th.AccentText,
			"accent_fill": th.AccentFill, "tile_done": th.TileDone, "cal_header": th.CalHeader,
			"cal_name": th.CalName, "cal_today_header": th.CalTodayHeader,
			"cal_today_text": th.CalTodayText, "cal_today_cell": th.CalTodayCell,
		}
		for name, w := range want {
			if h(got[name]) != w[i] {
				t.Errorf("dark=%v %s = %s, want %s", th.Dark, name, h(got[name]), w[i])
			}
		}
	}
}

type pair struct {
	what   string
	fg, bg color.RGBA
}

func check(t *testing.T, min float64, pairs []pair) {
	t.Helper()
	for _, p := range pairs {
		if r := Contrast(p.fg, p.bg); r < min {
			t.Errorf("%s: %s on %s is %.2f:1, want at least %.1f:1", p.what, h(p.fg), h(p.bg), r, min)
		}
	}
}

// TextPairs is every text colour on every fill the app draws it on.
func TextPairs(th Theme) []pair {
	var ps []pair
	for _, bg := range []struct {
		n string
		c color.RGBA
	}{{"background", th.Background}, {"panel", th.Panel}, {"tile", th.Tile}, {"cal_cell", th.CalCell}} {
		ps = append(ps,
			pair{"text on " + bg.n, th.Text, bg.c},
			pair{"text_muted on " + bg.n, th.TextMuted, bg.c},
			pair{"error on " + bg.n, th.Error, bg.c},
			pair{"success on " + bg.n, th.Success, bg.c},
			pair{"link on " + bg.n, th.Link, bg.c},
			pair{"accent_text on " + bg.n, th.AccentText, bg.c},
		)
	}
	return append(ps,
		pair{"done task", th.Text, th.TileDone},
		pair{"day header", th.Text, th.CalHeader},
		pair{"person name", th.Text, th.CalName},
		pair{"today's column", th.Text, th.CalTodayCell},
		pair{"today's header", th.CalTodayText, th.CalTodayHeader},
		pair{"header text", th.OnHeader, th.Header},
		pair{"header button", th.OnHeader, th.HeaderButton},
		pair{"primary button", th.OnPrimary, th.Primary},
		pair{"pressed button", th.OnPrimary, th.Pressed},
		pair{"selected tab", th.OnPrimary, th.Primary},
		pair{"danger button", th.OnError, th.Error},
		pair{"PIN key", th.Text, th.Background},
		pair{"PIN cancel key", th.Error, th.Background},
	)
}

func TestTextContrast(t *testing.T) {
	for _, th := range []Theme{Light, Dark} {
		check(t, 4.5, TextPairs(th))
	}
}

// A button whose label identifies it needs no 3:1 edge (WCAG 1.4.11), such as a header button: its white
// label is checked in TextPairs.
func TestControlContrast(t *testing.T) {
	for _, th := range []Theme{Light, Dark} {
		check(t, 3, []pair{
			{"field outline on panel", th.ControlBorder, th.Panel},
			{"off switch outline on panel", th.ControlBorder, th.Panel},
			{"off switch outline on background", th.ControlBorder, th.Background},
			{"off switch knob on its track", th.TextMuted, th.Border},
			{"on switch on panel", th.Primary, th.Panel},
			{"on switch on background", th.Primary, th.Background},
			{"on switch knob", th.OnPrimary, th.Primary},
			{"secondary button outline on panel", th.Primary, th.Panel},
			{"empty page or PIN dot on panel", th.ControlBorder, th.Panel},
			{"current page or entered PIN dot on panel", th.Primary, th.Panel},
			{"thumbs-up of a done task", th.Primary, th.TileDone},
		})
	}
}
