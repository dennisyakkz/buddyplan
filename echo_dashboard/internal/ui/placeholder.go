// Package ui draws the app's screens. For now it holds only the placeholder shown until the port of
// dashboard_app is built (see ../../CLAUDE.md).
package ui

import (
	_ "embed"
	"image"
	"image/color"
	"image/draw"
	"sync"

	"golang.org/x/image/font"
	"golang.org/x/image/font/opentype"
	"golang.org/x/image/math/fixed"
)

// The brand fonts, copied from dashboard_app/app/src/main/res/font.
var (
	//go:embed fonts/plus_jakarta_sans_bold.ttf
	jakartaBold []byte
	//go:embed fonts/inter_regular.ttf
	interRegular []byte
)

// Brand colors from brand/brandbook.md.
var (
	teal     = color.RGBA{0x2C, 0x6A, 0x6B, 0xff}
	offWhite = color.RGBA{0xF7, 0xFA, 0xFC, 0xff}
	slate    = color.RGBA{0x2D, 0x37, 0x48, 0xff}
	muted    = color.RGBA{0x71, 0x80, 0x96, 0xff}
)

var (
	facesOnce sync.Once
	faces     map[string]*opentype.Font
)

func face(name string, size float64) font.Face {
	facesOnce.Do(func() {
		faces = map[string]*opentype.Font{}
		for n, b := range map[string][]byte{"bold": jakartaBold, "regular": interRegular} {
			f, err := opentype.Parse(b)
			if err != nil {
				panic(err) // embedded: a bad file is a broken build
			}
			faces[n] = f
		}
	})
	f, err := opentype.NewFace(faces[name], &opentype.FaceOptions{Size: size, DPI: 72, Hinting: font.HintingFull})
	if err != nil {
		panic(err)
	}
	return f
}

// Placeholder draws the screen shown until the real dashboard exists, at the page's size.
func Placeholder(dst *image.RGBA, version, osVersion string) {
	w, h := dst.Rect.Dx(), dst.Rect.Dy()
	draw.Draw(dst, dst.Rect, image.NewUniform(offWhite), image.Point{}, draw.Src)
	header := h / 8
	draw.Draw(dst, image.Rect(0, 0, w, header), image.NewUniform(teal), image.Point{}, draw.Src)
	text(dst, face("bold", float64(header)*0.45), w/32, header*2/3, "Buddyplan", offWhite)
	text(dst, face("bold", float64(h)/16), w/16, h/2, "Het dashboard wordt gebouwd.", slate)
	text(dst, face("regular", float64(h)/36), w/16, h/2+h/12, "echo_dashboard "+version+" op TECHO5 "+osVersion, muted)
}

func text(dst *image.RGBA, f font.Face, x, y int, s string, c color.Color) {
	(&font.Drawer{Dst: dst, Src: image.NewUniform(c), Face: f, Dot: fixed.P(x, y)}).DrawString(s)
}
