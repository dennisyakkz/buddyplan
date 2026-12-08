// Package palette maps the backend's person and agenda colours to the brand's eight colour labels and
// their chip colours, ported from dashboard_app's ColorPalette. The labels and values match
// backend/app/services/color_palette.py and brand/brandbook.md.
package palette

import (
	"image/color"
	"slices"
	"strconv"
	"strings"
)

// Labels are the brand's colour labels, in order.
var Labels = []string{"rood", "oranje", "geel", "groen", "blauw", "teal", "paars", "bruin"}

var lightBG = map[string]string{
	"rood": "#FED7D7", "oranje": "#FEEBC8", "geel": "#FEFCBF", "groen": "#C6F6D5",
	"blauw": "#EBF8FF", "teal": "#E6FFFA", "paars": "#EBF4FF", "bruin": "#EDF2F7",
}

var lightText = map[string]string{
	"rood": "#9B2C2C", "oranje": "#9C4221", "geel": "#744210", "groen": "#22543D",
	"blauw": "#2B6CB0", "teal": "#234E52", "paars": "#4C51BF", "bruin": "#4A5568",
}

// In dark mode the chip background is the light text colour.
var darkBG = lightText

var darkText = map[string]string{
	"rood": "#FFF5F5", "oranje": "#FFFAF0", "geel": "#FFFFF0", "groen": "#F0FFF4",
	"blauw": "#EBF8FF", "teal": "#E6FFFA", "paars": "#EBF4FF", "bruin": "#F7FAFC",
}

var legacyHex = map[string]string{
	"#e74c3c": "rood", "#e67e22": "oranje", "#f1c40f": "geel", "#27ae60": "groen",
	"#1abc9c": "teal", "#3498db": "blauw", "#2980b9": "blauw", "#9b59b6": "paars",
	"#e91e63": "rood", "#795548": "bruin", "#607d8b": "bruin", "#2c3e50": "bruin",
	"#1e88e5": "blauw", "#43a047": "groen", "#e53935": "rood", "#fb8c00": "oranje",
	"#8e24aa": "paars", "#00acc1": "teal",
}

// ResolveLabel prefers a valid explicit label, then the label nearest to the hex colour.
func ResolveLabel(hex, label string) string {
	if l := strings.ToLower(strings.TrimSpace(label)); slices.Contains(Labels, l) {
		return l
	}
	return HexToLabel(hex)
}

// MigrateStoredColor turns a stored colour, label or hex, into a label; the first label when unknown.
func MigrateStoredColor(value string) string {
	v := strings.TrimSpace(value)
	if v == "" {
		return Labels[0]
	}
	if l := HexToLabel(v); l != "" {
		return l
	}
	return Labels[0]
}

// MigrateStoredColorOrEmpty is the label of the first colour given that is known, "" when none is.
func MigrateStoredColorOrEmpty(colors ...string) string {
	for _, c := range colors {
		if l := HexToLabel(c); l != "" {
			return l
		}
	}
	return ""
}

// HexToLabel maps a label, a legacy palette colour or the nearest brand background to a label, or ""
// when it is none of these.
func HexToLabel(hex string) string {
	raw := strings.ToLower(strings.TrimSpace(hex))
	if raw == "" {
		return ""
	}
	if slices.Contains(Labels, raw) {
		return raw
	}
	if l, ok := legacyHex[raw]; ok {
		return l
	}
	c, ok := parseHex(raw)
	if !ok {
		return ""
	}
	best, bestD := "", -1
	for _, l := range Labels {
		b, _ := parseHex(lightBG[l])
		if d := distance(c, b); bestD < 0 || d < bestD {
			best, bestD = l, d
		}
	}
	return best
}

// Chip gives the background and text colour of a label's chip, false for an unknown label.
func Chip(label string, dark bool) (bg, text color.RGBA, ok bool) {
	l := strings.ToLower(strings.TrimSpace(label))
	if !slices.Contains(Labels, l) {
		return bg, text, false
	}
	if dark {
		bg, _ = parseHex(darkBG[l])
		text, _ = parseHex(darkText[l])
	} else {
		bg, _ = parseHex(lightBG[l])
		text, _ = parseHex(lightText[l])
	}
	return bg, text, true
}

// DefaultChip is the chip of an item without a colour, as the web's .cal-chip.
func DefaultChip(dark bool) (bg, text color.RGBA) {
	if dark {
		bg, _ = parseHex("#4A5568")
		text, _ = parseHex("#EDF2F7")
	} else {
		bg, _ = parseHex("#EEF2F7")
		text, _ = parseHex("#2D3748")
	}
	return bg, text
}

// AccentHex is a label's strong colour as #RRGGBB (its light-mode text colour), for a mark such as a
// ring or a dot on the device's home screen; false for a label that is not one of Labels. The chip
// backgrounds are too pale for that.
func AccentHex(label string) (string, bool) {
	hex, ok := lightText[strings.ToLower(strings.TrimSpace(label))]
	return hex, ok
}

// DarkAccentHex is the colour a label shows in the app's dark mode as #RRGGBB: its dark chip fill, under
// near-white text. That fill is the same strong colour as AccentHex, so the device draws it as given
// instead of lightening it. False for a label that is not one of Labels.
func DarkAccentHex(label string) (string, bool) {
	hex, ok := darkBG[strings.ToLower(strings.TrimSpace(label))]
	return hex, ok
}

// Swatch is the colour shown for a label in the settings.
func Swatch(label string) color.RGBA {
	hex, ok := lightBG[strings.ToLower(strings.TrimSpace(label))]
	if !ok {
		hex = "#EDF2F7"
	}
	c, _ := parseHex(hex)
	return c
}

func parseHex(s string) (color.RGBA, bool) {
	if len(s) != 7 || s[0] != '#' {
		return color.RGBA{}, false
	}
	v, err := strconv.ParseUint(s[1:], 16, 32)
	if err != nil {
		return color.RGBA{}, false
	}
	return color.RGBA{uint8(v >> 16), uint8(v >> 8), uint8(v), 0xff}, true
}

func distance(a, b color.RGBA) int {
	dr, dg, db := int(a.R)-int(b.R), int(a.G)-int(b.G), int(a.B)-int(b.B)
	return dr*dr + dg*dg + db*db
}
