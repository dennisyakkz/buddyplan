package palette

import (
	"image/color"
	"math"
	"slices"
	"testing"
)

// Ported from dashboard_app's ColorPaletteTest.

func TestLabelsMatchTheBrandbook(t *testing.T) {
	// backend/app/services/color_palette.py BRAND_LABELS
	if !slices.Equal(Labels, []string{"rood", "oranje", "geel", "groen", "blauw", "teal", "paars", "bruin"}) {
		t.Errorf("labels %v", Labels)
	}
}

func TestHexToLabel(t *testing.T) {
	for in, want := range map[string]string{
		" Groen ":     "groen",
		"#3498DB":     "blauw", // legacy palette
		"#FED7D7":     "rood",  // exact brand background
		"#FFD0D0":     "rood",  // nearest brand colour
		"not-a-color": "",
		"":            "",
	} {
		if got := HexToLabel(in); got != want {
			t.Errorf("HexToLabel(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestResolveLabelPrefersTheExplicitLabel(t *testing.T) {
	if got := ResolveLabel("#e74c3c", "Paars"); got != "paars" {
		t.Error(got)
	}
	if got := ResolveLabel("#e74c3c", "magenta"); got != "rood" {
		t.Error(got)
	}
	if got := ResolveLabel("", ""); got != "" {
		t.Error(got)
	}
}

func TestMigrateStoredColorAlwaysReturnsALabel(t *testing.T) {
	for in, want := range map[string]string{"": "rood", "onzin": "rood", "#1abc9c": "teal"} {
		if got := MigrateStoredColor(in); got != want {
			t.Errorf("MigrateStoredColor(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestChipColours(t *testing.T) {
	bg, text, ok := Chip("Groen", false)
	if !ok || bg != (rgb(0xC6, 0xF6, 0xD5)) || text != rgb(0x22, 0x54, 0x3D) {
		t.Errorf("light groen %v %v %v", bg, text, ok)
	}
	bg, text, ok = Chip("groen", true)
	if !ok || bg != rgb(0x22, 0x54, 0x3D) || text != rgb(0xF0, 0xFF, 0xF4) {
		t.Errorf("dark groen %v %v %v", bg, text, ok)
	}
	if _, _, ok := Chip("magenta", false); ok {
		t.Error("unknown label gave a chip")
	}
}

func rgb(r, g, b uint8) color.RGBA { return color.RGBA{r, g, b, 0xff} }

// VER-ECH-050 (REQ-DSH-044): every chip's text is readable on its fill, in both modes.
func TestChipContrast(t *testing.T) {
	lum := func(c color.RGBA) float64 {
		ch := func(v uint8) float64 {
			x := float64(v) / 255
			if x <= 0.04045 {
				return x / 12.92
			}
			return math.Pow((x+0.055)/1.055, 2.4)
		}
		return 0.2126*ch(c.R) + 0.7152*ch(c.G) + 0.0722*ch(c.B)
	}
	ratio := func(a, b color.RGBA) float64 {
		la, lb := lum(a), lum(b)
		return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)
	}
	for _, dark := range []bool{false, true} {
		for _, l := range Labels {
			bg, fg, _ := Chip(l, dark)
			if r := ratio(fg, bg); r < 4.5 {
				t.Errorf("dark=%v %s: %.2f:1", dark, l, r)
			}
		}
		bg, fg := DefaultChip(dark)
		if r := ratio(fg, bg); r < 4.5 {
			t.Errorf("dark=%v default chip: %.2f:1", dark, r)
		}
	}
}
