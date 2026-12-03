package palette

import (
	"image/color"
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
