package app

import (
	"context"
	"errors"
	"fmt"
	"image"
	"log"
	"strings"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/api"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/palette"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/ui"
)

// The texts of the login (REQ-DSH-015), as on the tablet.
const (
	msgFieldsRequired = "Vul gebruikersnaam en wachtwoord in"
	msgLoggingIn      = "Bezig met inloggen…"
	msgLoggedIn       = "Succesvol ingelogd"
	msgLoginFailed    = "Inloggen mislukt. Controleer URL en gegevens."
	msgUsersLoading   = "Gebruikers ophalen…"
	msgUsersFailed    = "Ophalen mislukt. Controleer server-URL en login."
	msgUsersNone      = "Geen gebruikers met takensysteem gevonden."
	msgPinSaved       = "Pincode opgeslagen"
)

// msgLookFromDevice replaces the dark mode switch from protocol 6 (REQ-ECH-051).
const msgLookFromDevice = "Licht of donker stel je in bij de instellingen van het apparaat."

type settingsTab int

const (
	tabConnectie settingsTab = iota
	tabTaken
	tabBeveiliging
	tabSysteem
	tabUpdates
)

// The tablet's tabs without 'Apps' (REQ-ECH-016).
var tabNames = []string{"Connectie", "Taken", "Beveiliging", "Systeem", "Updates"}

type tone int

const (
	muted tone = iota
	failure
	success
)

type usersState int

const (
	usersLoading usersState = iota
	usersFailed
	usersLoaded
)

// settingsUI is what the settings screen shows and is busy with.
type settingsUI struct {
	tab             settingsTab
	url, user, pass TextInput
	feedback        string
	feedbackTone    tone
	busy            bool
	users           []api.AppUser
	usersState      usersState
	pinOn           bool
	pinFeedback     string
	usersPage       int             // the page of persons on 'Taken' (REQ-ECH-019)
	usersArea       image.Rectangle // where the last frame put them, for swipes
}

// showSettings opens the settings on tab.
func (a *App) showSettings(tab settingsTab) {
	a.view = viewSettings
	a.set = settingsUI{
		url:   TextInput{Label: "Server URL", Kind: "url", Value: a.settings.ServerURL},
		user:  TextInput{Label: "Gebruikersnaam", Kind: "text"},
		pass:  TextInput{Label: "Wachtwoord", Kind: "password"},
		pinOn: a.settings.PinEnabled,
	}
	a.selectTab(tab)
}

func (a *App) selectTab(tab settingsTab) {
	a.set.tab = tab
	if tab == tabTaken {
		a.set.usersPage = 0
		a.loadUsers()
	}
}

func (a *App) closeSettings() {
	a.editor.cancel()
	if a.conn != nil {
		_ = a.conn.Keyboard(hostFieldDown)
	}
	a.view = viewHome
}

// deviceName is the name sent at login, with the model from the hello's size (REQ-ECH-016).
func (a *App) deviceName() string {
	model := "Echo Show 8"
	if a.conn != nil && image.Pt(a.conn.Hello.W, a.conn.Hello.H) == Show5 {
		model = "Echo Show 5"
	}
	if a.conn != nil && a.conn.Hello.Name != "" {
		return model + " (" + a.conn.Hello.Name + ")"
	}
	return model
}

// login logs in to the typed server. The URL, the login and the cache change only when it succeeds
// (REQ-DSH-015).
func (a *App) login() {
	url := strings.TrimRight(strings.TrimSpace(a.set.url.Value), "/")
	user, pass := strings.TrimSpace(a.set.user.Value), a.set.pass.Value
	if user == "" || pass == "" {
		a.set.feedback, a.set.feedbackTone = msgFieldsRequired, failure
		return
	}
	a.set.busy = true
	a.set.feedback, a.set.feedbackTone = msgLoggingIn, muted
	deviceID, deviceName := a.settings.DeviceID, a.deviceName()
	a.background(func() func() {
		var l api.Login
		err := errors.New("geen serveradres")
		if url != "" {
			// A client of its own: no token, so the current login's token never goes to another server.
			c := &api.Client{BaseURL: func() string { return url }, HTTP: a.client.HTTP}
			ctx, cancel := context.WithTimeout(a.ctx, 30*time.Second)
			l, err = c.Login(ctx, user, pass, deviceID, deviceName)
			cancel()
		}
		return func() {
			a.set.busy = false
			if err != nil {
				log.Printf("app: login failed: %v", err)
				a.set.feedback, a.set.feedbackTone = msgLoginFailed, failure
				return
			}
			if a.syncStop != nil {
				a.syncStop() // before the reset, so no sync for the old login refills the cache
			}
			a.settings.ServerURL, a.settings.Token, a.settings.LoggedInAs = url, l.Token, l.Name
			a.saveSettings()
			a.creds.Store(&credentials{url: url, token: l.Token})
			if err := a.repo.Reset(); err != nil {
				log.Printf("app: clearing the cache: %v", err)
			}
			a.hasData = false
			a.publishGlance() // nothing cached for the new login yet: removed (REQ-ECH-021)
			a.clearVoice()    // the old login's voice token goes; the first sync asks a new one (REQ-ECH-040)
			a.clearAccess()   // and the old server's access setting (REQ-ECH-060)
			a.clearGuidance() // and its task guidance (REQ-ECH-070)
			a.set.url.Value, a.set.user.Value, a.set.pass.Value = url, "", ""
			a.set.feedback, a.set.feedbackTone = msgLoggedIn, success
			a.startSync(a.ctx)
		}
	})
}

// loadUsers fetches the persons for the tab 'Taken' (REQ-DSH-016).
func (a *App) loadUsers() {
	a.set.usersState, a.set.users = usersLoading, nil
	a.background(func() func() {
		ctx, cancel := context.WithTimeout(a.ctx, 30*time.Second)
		defer cancel()
		users, err := a.client.AppUsers(ctx)
		return func() {
			if a.view != viewSettings || a.set.tab != tabTaken {
				return
			}
			if err != nil {
				log.Printf("app: fetching persons: %v", err)
				a.set.usersState = usersFailed
				return
			}
			a.set.users, a.set.usersState = users, usersLoaded
			if a.settings.UserEnabled == nil {
				a.settings.UserEnabled = map[int]bool{}
			}
			if a.settings.UserColors == nil {
				a.settings.UserColors = map[int]string{}
			}
			for _, u := range users {
				if _, seen := a.settings.UserEnabled[u.ID]; !seen {
					a.settings.UserEnabled[u.ID] = true
				}
				if u.ProfileColor != "" {
					a.settings.UserColors[u.ID] = palette.MigrateStoredColor(u.ProfileColor)
				}
			}
			a.saveSettings()
		}
	})
}

func (a *App) saveSettings() {
	if err := a.store.SaveSettings(a.settings); err != nil {
		log.Printf("app: saving the settings: %v", err)
	}
}

// choosePin opens the keypad to choose a new PIN (REQ-ECH-014).
func (a *App) choosePin() {
	a.pin = &pinPad{
		title: "Kies een pincode",
		check: func(pin string) (bool, string) {
			a.settings.PinEnabled, a.settings.Pin = true, pin
			a.saveSettings()
			a.set.pinFeedback = msgPinSaved
			a.pin = nil
			return true, ""
		},
		onCancel: func() { a.pin = nil },
	}
}

func (a *App) togglePin() {
	a.set.pinFeedback = ""
	if a.set.pinOn {
		a.set.pinOn = false
		a.settings.PinEnabled, a.settings.Pin = false, ""
		a.saveSettings()
		return
	}
	a.set.pinOn = true
}

// drawSettings draws 'Instellingen' (REQ-DSH-014, REQ-ECH-016).
func (a *App) drawSettings(c *ui.Canvas, th ui.Theme) {
	c.Fill(c.Bounds(), th.Background)
	body := c.Header(th, "Instellingen")
	c.CloseButton(th, "close", c.Bounds().Max.X-ui.Margin, a.closeSettings)

	// The tab bar.
	bar := image.Rect(body.Min.X+ui.Margin, body.Min.Y+16, body.Max.X-ui.Margin, body.Min.Y+16+56)
	w := bar.Dx() / len(tabNames)
	for i, name := range tabNames {
		r := image.Rect(bar.Min.X+i*w+4, bar.Min.Y, bar.Min.X+(i+1)*w-4, bar.Max.Y)
		bg, fg := th.Panel, th.Text
		if settingsTab(i) == a.set.tab {
			bg, fg = th.Primary, th.OnPrimary
		}
		c.RoundRect(r, ui.Radius, bg)
		c.TextIn(r, ui.Bold, ui.ButtonSize, ui.Center, name, fg)
		tab := settingsTab(i)
		c.OnTap("tab:"+name, r, func() { a.selectTab(tab) })
	}

	content := image.Rect(body.Min.X+2*ui.Margin, bar.Max.Y+32, body.Max.X-2*ui.Margin, body.Max.Y-ui.Margin)
	switch a.set.tab {
	case tabConnectie:
		a.drawConnectie(c, th, content)
	case tabTaken:
		a.drawTaken(c, th, content)
	case tabBeveiliging:
		a.drawBeveiliging(c, th, content)
	case tabSysteem:
		a.drawSysteem(c, th, content)
	case tabUpdates:
		a.drawUpdates(c, th, content)
	}
}

func (a *App) drawConnectie(c *ui.Canvas, th ui.Theme, r image.Rectangle) {
	status := "Niet ingelogd"
	if a.loggedIn() {
		status = "Ingelogd als: " + a.settings.LoggedInAs
	}
	fields := []struct {
		id          string
		in          *TextInput
		placeholder string
	}{
		{"field:url", &a.set.url, "https://..."},
		{"field:user", &a.set.user, "Gebruikersnaam"},
		{"field:pass", &a.set.pass, "Wachtwoord"},
	}
	field := func(i int, fr image.Rectangle) {
		in := fields[i].in
		c.Field(th, fields[i].id, fr, in.Label, in.Value, fields[i].placeholder, in.Kind == "password",
			func() {
				if !a.set.busy {
					a.editField(in)
				}
			})
	}
	var login, feedback image.Rectangle
	if compact(c.Bounds()) {
		// Two rows on the Echo Show 5: the URL, then the login side by side (REQ-ECH-019).
		const btnW, gap = 200, 16
		col := r.Max.X - 280
		c.TextIn(image.Rect(col+gap, r.Min.Y+34, r.Max.X, r.Min.Y+ui.FieldHeight), ui.Bold, ui.TextSize, ui.Left, status, th.Text)
		field(0, image.Rect(r.Min.X, r.Min.Y, col, r.Min.Y+ui.FieldHeight))
		y := r.Min.Y + ui.FieldHeight + 20
		fw := (r.Dx() - btnW - 2*gap) / 2
		field(1, image.Rect(r.Min.X, y, r.Min.X+fw, y+ui.FieldHeight))
		field(2, image.Rect(r.Min.X+fw+gap, y, r.Min.X+2*fw+gap, y+ui.FieldHeight))
		login = image.Rect(r.Max.X-btnW, y+ui.FieldHeight-ui.ButtonH, r.Max.X, y+ui.FieldHeight)
		feedback = image.Rect(r.Min.X, y+ui.FieldHeight+4, r.Max.X, y+ui.FieldHeight+40)
	} else {
		col := r.Min.X + 640
		c.TextIn(image.Rect(col+48, r.Min.Y, r.Max.X, r.Min.Y+40), ui.Bold, ui.TextSize, ui.Left, status, th.Text)
		y := r.Min.Y
		for i := range fields {
			field(i, image.Rect(r.Min.X, y, col, y+ui.FieldHeight))
			y += ui.FieldHeight + 20
		}
		login = image.Rect(r.Min.X, y+8, r.Min.X+240, y+8+ui.ButtonH)
		feedback = image.Rect(r.Min.X+264, y+8, r.Max.X, y+8+ui.ButtonH)
	}
	c.Button(th, "login", login, "Inloggen", true, !a.set.busy, a.login)
	if a.set.feedback != "" {
		fc := th.TextMuted
		switch a.set.feedbackTone {
		case failure:
			fc = th.Error
		case success:
			fc = th.Success
		}
		c.TextIn(feedback, ui.Regular, ui.TextSize, ui.Left, a.set.feedback, fc)
	}
}

func (a *App) drawTaken(c *ui.Canvas, th ui.Theme, r image.Rectangle) {
	line := image.Rect(r.Min.X, r.Min.Y, r.Max.X, r.Min.Y+40)
	switch a.set.usersState {
	case usersLoading:
		c.TextIn(line, ui.Regular, ui.TextSize, ui.Left, msgUsersLoading, th.TextMuted)
		return
	case usersFailed:
		c.TextIn(line, ui.Regular, ui.TextSize, ui.Left, msgUsersFailed, th.Error)
		return
	}
	if len(a.set.users) == 0 {
		c.TextIn(line, ui.Regular, ui.TextSize, ui.Left, msgUsersNone, th.TextMuted)
		return
	}
	// Two columns of rows, a page at a time (REQ-ECH-019): the Show 8 has room for ten persons a
	// page, the Show 5 for four.
	const rowH, gap = 88, 12
	colW := (r.Dx() - 2*ui.Margin) / 2
	a.set.usersArea = r
	perCol := max(1, (r.Dy()+gap)/(rowH+gap))
	if len(a.set.users) > 2*perCol {
		perCol = max(1, (r.Dy()-dotsH+gap)/(rowH+gap)) // room for the dots
	}
	per := 2 * perCol
	pages := (len(a.set.users) + per - 1) / per
	a.set.usersPage = min(max(a.set.usersPage, 0), pages-1)
	page := a.set.usersPage
	drawDots(c, th, r, pages, page)
	for j, u := range a.set.users[page*per : min(len(a.set.users), (page+1)*per)] {
		x := r.Min.X + (j/perCol)*(colW+2*ui.Margin)
		y := r.Min.Y + (j%perCol)*(rowH+gap)
		row := image.Rect(x, y, x+colW, y+rowH)
		c.RoundRect(row, ui.Radius, th.Panel)
		c.TextIn(image.Rect(row.Min.X+20, row.Min.Y+8, row.Max.X-120, row.Min.Y+46), ui.Bold, ui.TextSize, ui.Left, u.Name, th.Text)
		if label := palette.MigrateStoredColorOrEmpty(u.ProfileColor, a.settings.UserColors[u.ID]); label != "" {
			c.Circle(image.Pt(row.Min.X+32, row.Min.Y+62), 11, th.Border) // the light swatches need an edge
			c.Circle(image.Pt(row.Min.X+32, row.Min.Y+62), 9, palette.Swatch(label))
			c.TextIn(image.Rect(row.Min.X+52, row.Min.Y+46, row.Max.X-120, row.Min.Y+80), ui.Regular, 18, ui.Left,
				"Kleur: "+label+" (wijzigen via webprofiel)", th.TextMuted)
		}
		id := u.ID
		on := a.settings.UserEnabled[id]
		sw := image.Rect(row.Max.X-100, row.Min.Y+22, row.Max.X-20, row.Min.Y+66)
		c.Switch(th, fmt.Sprintf("user:%d", id), row, sw, on, func() {
			a.settings.UserEnabled[id] = !a.settings.UserEnabled[id]
			a.saveSettings()
		})
	}
}

// switchRow draws a label with a switch on the right, the whole row tappable.
func switchRow(c *ui.Canvas, th ui.Theme, id string, r image.Rectangle, label string, on bool, action func()) {
	c.RoundRect(r, ui.Radius, th.Panel)
	c.TextIn(image.Rect(r.Min.X+24, r.Min.Y, r.Max.X-120, r.Max.Y), ui.Regular, ui.TextSize, ui.Left, label, th.Text)
	c.Switch(th, id, r, image.Rect(r.Max.X-104, r.Min.Y+(r.Dy()-44)/2, r.Max.X-24, r.Min.Y+(r.Dy()+44)/2), on, action)
}

func (a *App) drawBeveiliging(c *ui.Canvas, th ui.Theme, r image.Rectangle) {
	row := image.Rect(r.Min.X, r.Min.Y, r.Min.X+760, r.Min.Y+80)
	switchRow(c, th, "pin-toggle", row, "Instellingen beveiligen met pincode", a.set.pinOn, a.togglePin)
	if !a.set.pinOn {
		return
	}
	y := row.Max.Y + 32
	c.TextIn(image.Rect(r.Min.X, y, r.Max.X, y+32), ui.Regular, ui.LabelSize, ui.Left, "Pincode (4 cijfers)", th.TextMuted)
	label := "Pincode kiezen"
	if a.settings.PinEnabled {
		label = "Pincode wijzigen"
	}
	c.Button(th, "pin-choose", image.Rect(r.Min.X, y+40, r.Min.X+300, y+40+ui.ButtonH), label, true, true, a.choosePin)
	if a.set.pinFeedback != "" {
		c.TextIn(image.Rect(r.Min.X+324, y+40, r.Max.X, y+40+ui.ButtonH), ui.Regular, ui.TextSize, ui.Left, a.set.pinFeedback, th.Success)
	}
}

func (a *App) drawSysteem(c *ui.Canvas, th ui.Theme, r image.Rectangle) {
	row := image.Rect(r.Min.X, r.Min.Y, r.Min.X+760, r.Min.Y+80)
	if a.followsLook() {
		// The device's settings hold light and dark (REQ-ECH-051)
		c.TextIn(row, ui.Regular, ui.TextSize, ui.Left, msgLookFromDevice, th.TextMuted)
	} else {
		switchRow(c, th, "dark", row, "Donkere modus", a.settings.DarkMode, func() {
			a.settings.DarkMode = !a.settings.DarkMode
			a.saveSettings()
		})
	}
	// 'Systeeminstellingen openen' waits for a protocol change (REQ-ECH-015) and is not shown until then.
}
