package ui

import (
	"encoding/json"
	"os"
	"strings"
	"testing"
)

// VER-ECH-017 (REQ-ECH-017): every icon of the icon list is in the app's font, by its name or the
// mobile app's alias for it.
func TestEveryListedIconIsInTheFont(t *testing.T) {
	b, err := os.ReadFile("../../../backend/app/static/data/material-icons.json")
	if err != nil {
		t.Fatal(err)
	}
	var list []struct{ ID string }
	if err := json.Unmarshal(b, &list); err != nil {
		t.Fatal(err)
	}
	for _, it := range list {
		switch name, ok := strings.CutPrefix(it.ID, "md:"); {
		case ok:
			if _, found := symbolPoints[name]; !found {
				t.Errorf("%s is not in icons/symbols.ttf", it.ID)
			}
		default:
			if _, found := klikoImage(strings.TrimPrefix(it.ID, "custom:")); !found {
				t.Errorf("%s has no image", it.ID)
			}
		}
	}
	if NormalizeIcon("walk") != "md:directions_walk" || NormalizeIcon("") != DefaultIcon || NormalizeIcon("onbekend") != DefaultIcon {
		t.Error("legacy names")
	}
}
