package app

import (
	"context"
	"errors"
	"fmt"
	"image"
	"log"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/api"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/ui"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/update"
)

// ErrRestart is Run's answer after an update was put in place: exit with host.RestartCode.
var ErrRestart = errors.New("app: update installed, restart")

// The texts of the tab 'Updates' (REQ-DSH-050, REQ-ECH-030, REQ-ECH-031); the first ones as on the tablet.
const (
	msgCheckLoginFirst = "Log eerst in via de tab Connectie."
	msgChecking        = "Bezig met controleren…"
	msgCheckFailed     = "Controleren mislukt. Controleer server-URL en login."
	msgNoUpdate        = "Er staat nog geen update op de server."
	msgLatest          = "Je gebruikt de nieuwste versie."
	msgAvailable       = "Update beschikbaar."
	msgInstalling      = "Update wordt geïnstalleerd…"
	msgBadFile         = "De update is niet geïnstalleerd: het bestand klopt niet."
	msgDownloadFailed  = "Download mislukt."
	msgRolledBackFmt   = "Versie %s is teruggezet en wordt niet opnieuw geïnstalleerd."
)

// installTimeout bounds downloading and checking a new version.
const installTimeout = 10 * time.Minute

// updatesUI is the tab 'Updates': a status line, and the question to install a newer version.
type updatesUI struct {
	status     string
	statusTone tone
	busy       bool
	offer      *api.EchoRelease // asked 'Nieuwe versie … installeren?'
	installing bool
}

func (a *App) updater() *update.Updater {
	key := a.opt.ReleaseKey
	if key == nil {
		key = update.ReleaseKey
	}
	return &update.Updater{
		Server: a.client, Key: key, Installed: a.opt.Version,
		NewPath: a.opt.Env.New, RolledBack: a.opt.Env.RolledBack,
	}
}

// checkForUpdate asks the server for a newer version (REQ-DSH-050).
func (a *App) checkForUpdate() {
	u := &a.upd
	if !a.loggedIn() {
		u.status, u.statusTone = msgCheckLoginFirst, failure
		return
	}
	u.busy, u.status, u.statusTone = true, msgChecking, muted
	up := a.updater()
	a.background(func() func() {
		ctx, cancel := context.WithTimeout(a.ctx, 30*time.Second)
		defer cancel()
		rel, offer, err := up.Check(ctx)
		return func() {
			u.busy = false
			switch {
			case err != nil:
				log.Printf("app: update check failed: %v", err)
				u.status, u.statusTone = msgCheckFailed, failure
			case rel.Version == "":
				u.status, u.statusTone = msgNoUpdate, muted
			case offer:
				u.status, u.statusTone = msgAvailable, success
				u.offer = &rel
			case update.Newer(rel.Version, a.opt.Version):
				u.status, u.statusTone = fmt.Sprintf(msgRolledBackFmt, rel.Version), failure
			default:
				u.status, u.statusTone = msgLatest, success
			}
		}
	})
}

// install downloads, checks and puts the offered version in place, then stops the app so the device
// starts it; at once, without a second question (REQ-ECH-030).
func (a *App) install() {
	u := &a.upd
	rel := *u.offer
	u.offer, u.installing = nil, true
	up := a.updater()
	a.background(func() func() {
		ctx, cancel := context.WithTimeout(a.ctx, installTimeout)
		defer cancel()
		err := up.Install(ctx, rel)
		return func() {
			if err == nil {
				log.Printf("app: version %s is ready, restarting", rel.Version)
				a.restart()
				return
			}
			u.installing = false
			log.Printf("app: installing %s failed: %v", rel.Version, err)
			if errors.Is(err, update.ErrBadFile) {
				u.status, u.statusTone = msgBadFile, failure
			} else {
				u.status, u.statusTone = msgDownloadFailed, failure
			}
		}
	})
}

// uploadDate shows the backend's UTC upload time as the tablet does: dd-MM-yyyy HH:mm, local time.
func uploadDate(iso string) string {
	if len(iso) >= 19 {
		if t, err := time.Parse("2006-01-02T15:04:05", iso[:19]); err == nil {
			return t.Local().Format("02-01-2006 15:04")
		}
	}
	if iso == "" {
		return "onbekend"
	}
	return iso
}

func (a *App) drawUpdates(c *ui.Canvas, th ui.Theme, r image.Rectangle) {
	u := &a.upd
	c.TextIn(image.Rect(r.Min.X, r.Min.Y, r.Max.X, r.Min.Y+40), ui.Regular, ui.TextSize, ui.Left,
		"Geïnstalleerde versie: "+a.opt.Version, th.Text)
	btn := image.Rect(r.Min.X, r.Min.Y+64, r.Min.X+400, r.Min.Y+64+ui.ButtonH)
	c.Button(th, "update-check", btn, "Controleer op updates", true, !u.busy && !u.installing, a.checkForUpdate)
	if u.status != "" {
		col := th.TextMuted
		switch u.statusTone {
		case failure:
			col = th.Error
		case success:
			col = th.Success
		}
		c.TextIn(image.Rect(r.Min.X, btn.Max.Y+24, r.Max.X, btn.Max.Y+64), ui.Regular, ui.TextSize, ui.Left, u.status, col)
	}
}

// drawUpdatePrompt asks to install the offered version; 'Later' changes nothing.
func (a *App) drawUpdatePrompt(c *ui.Canvas, th ui.Theme, rel api.EchoRelease) {
	c.ClearHits()
	b := c.Bounds()
	c.Fill(b, th.Overlay)
	card := image.Rect(b.Dx()/2-320, b.Dy()/2-170, b.Dx()/2+320, b.Dy()/2+170)
	c.RoundRect(card, 20, th.Panel)
	c.TextIn(image.Rect(card.Min.X+32, card.Min.Y+24, card.Max.X-32, card.Min.Y+76), ui.Bold, ui.TitleSize, ui.Center, "Update beschikbaar", th.Text)
	text := "Er is een nieuwe versie beschikbaar (versie " + rel.Version + ", geüpload op " + uploadDate(rel.UploadedAt) + ")."
	lh := ui.LineHeight(ui.Regular, 22)
	y := card.Min.Y + 92
	for _, l := range ui.Wrap(ui.Regular, 22, text, card.Dx()-64, 2) {
		c.TextIn(image.Rect(card.Min.X+32, y, card.Max.X-32, y+lh), ui.Regular, 22, ui.Center, l, th.TextMuted)
		y += lh
	}
	c.TextIn(image.Rect(card.Min.X+32, y+8, card.Max.X-32, y+8+lh), ui.Bold, 22, ui.Center, "Nieuwe versie "+rel.Version+" installeren?", th.Text)
	bw := (card.Dx() - 64 - 24) / 2
	later := image.Rect(card.Min.X+32, card.Max.Y-32-ui.ButtonH, card.Min.X+32+bw, card.Max.Y-32)
	inst := image.Rect(later.Max.X+24, later.Min.Y, card.Max.X-32, later.Max.Y)
	c.Button(th, "update-later", later, "Later", false, true, func() { a.upd.offer = nil })
	c.Button(th, "update-install", inst, "Installeren", true, true, a.install)
}

// drawInstalling covers the screen while the new version is fetched; it takes no taps.
func drawInstalling(c *ui.Canvas, th ui.Theme) {
	c.ClearHits()
	b := c.Bounds()
	c.Fill(b, th.Background)
	c.TextIn(image.Rect(0, b.Dy()/2-60, b.Dx(), b.Dy()/2), ui.Bold, 36, ui.Center, msgInstalling, th.Text)
	c.TextIn(image.Rect(0, b.Dy()/2+10, b.Dx(), b.Dy()/2+50), ui.Regular, ui.TextSize, ui.Center,
		"De app start daarna vanzelf opnieuw.", th.TextMuted)
}
