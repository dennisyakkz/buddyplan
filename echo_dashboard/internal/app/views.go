package app

import (
	"fmt"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/syncer"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/ui"
)

// drawHome is the screen until the dashboard's own screens are built (step 4): the header with the
// settings button, and what the app knows.
func (a *App) drawHome(c *ui.Canvas, th ui.Theme) {
	c.Fill(c.Bounds(), th.Background)
	body := c.Header(th, "Buddyplan")
	c.HeaderButton(th, "settings", c.Bounds().Max.X-ui.Margin, "Instellingen", a.openSettings)

	x, y := body.Min.X+ui.Margin*2, body.Min.Y+body.Dy()/3
	c.Text(ui.Bold, 44, x, y, "Het dashboard wordt gebouwd.", th.Text)
	status := "Niet ingelogd"
	if a.loggedIn() {
		status = "Ingelogd als: " + a.settings.LoggedInAs + " · " + map[syncer.State]string{
			syncer.Connected: "verbonden", syncer.Offline: "offline", syncer.Syncing: "bijwerken…",
		}[a.syncState]
	}
	c.Text(ui.Regular, ui.TextSize, x, y+60, status, th.TextMuted)
	if a.hasData {
		c.Text(ui.Regular, ui.TextSize, x, y+100, fmt.Sprintf("Vandaag: %d taken", len(a.dashboard.Todo)), th.TextMuted)
	}
	c.Text(ui.Regular, ui.LabelSize, x, body.Max.Y-ui.Margin, "Buddyplan "+a.opt.Version+" · TECHO5 "+a.opt.Env.OSVersion, th.TextMuted)
}

// openSettings asks the PIN first when one is set and the app is logged in (REQ-DSH-011).
func (a *App) openSettings() {
	if !a.loggedIn() || !a.settings.PinEnabled || a.settings.Pin == "" {
		a.showSettings(tabConnectie)
		return
	}
	a.pin = &pinPad{
		title: "Voer pincode in",
		check: func(pin string) (bool, string) {
			if pin != a.settings.Pin {
				return false, "Onjuiste pincode"
			}
			a.pin = nil
			a.showSettings(tabConnectie)
			return true, ""
		},
		onCancel: func() { a.pin = nil },
	}
}
