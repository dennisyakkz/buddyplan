package app

import (
	"image"
	"image/color"
	"math"
	"strconv"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/palette"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/syncer"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/ui"
)

// The dashboard's timings.
const (
	DayViewIdle      = 2 * time.Minute        // the day view closes after this long without a touch (REQ-DSH-023)
	ToastTime        = 4 * time.Second        // a message stays this long (REQ-ECH-017)
	DayCheckInterval = 30 * time.Second       // how often the app checks for a new day (REQ-DSH-006)
	spinInterval     = 125 * time.Millisecond // the refresh spinner's steps (REQ-DSH-027)
)

// The dashboard's texts, as on the tablet.
const (
	msgConnecting     = "Verbinding maken…"
	msgNoItems        = "Geen items"
	msgDone           = "Ik heb het gedaan"
	msgSessionTitle   = "Sessie verlopen"
	msgSessionExpired = "Sessie verlopen, u moet opnieuw inloggen."
)

// Layout of the 1280×800 screen: a quarter for the tasks, the rest for the agenda, as on the tablet. The
// Echo Show 5 gives the tasks a third and has lower day rows (REQ-ECH-019).
const (
	edge      = 24 // controls stay clear of the OS's edges (REQ-ECH-012)
	panelGap  = 12
	panelHead = 72
	tileH     = 88
	tileGap   = 8
	dayRowH   = 112
	dayRowH5  = 88
	dotsH     = 24
)

// dashUI is what the dashboard shows beside the data.
type dashUI struct {
	taskPage int
	day      *dayView
	popup    *data.TodoItem
	override map[string]data.TodoState // shown at once after 'Ik heb het gedaan', until the answer
	toast    string
	toastGen int
	expired  bool
	spinning bool

	// Where the last frame put them, for swipes.
	tasksArea, calArea, dayArea image.Rectangle
}

type dayView struct {
	index   int
	day     data.WeekDay
	person  string // "" for everyone
	page    int
	touched time.Time
}

// ShownDays is how many days the agenda shows on the Echo Show 5, from today at first (REQ-ECH-007).
const ShownDays = 3

// todayMonday is the Monday of the OS's today; viewMonday the Monday of the week on screen, or of the
// first of the days on screen on the Echo Show 5. They are called from the syncer's goroutine too.
func (a *App) todayMonday() string { return data.MondayOf(data.Today(a.now())) }

func (a *App) viewMonday() string {
	if a.threeDays.Load() {
		return data.MondayOf(a.viewStart())
	}
	if w := a.viewWeek.Load(); w != nil && *w != "" {
		return *w
	}
	return a.todayMonday() // the current week, also after a new week starts
}

// viewStart is the first of the days on screen on the Echo Show 5: today, also after a new day starts,
// until the user moves on.
func (a *App) viewStart() string {
	if d := a.viewDay.Load(); d != nil && *d != "" {
		return *d
	}
	return data.Today(a.now())
}

// agendaView is what the agenda shows: a week by its Monday, or ShownDays days from a date.
type agendaView struct {
	days  bool
	start string
}

func (a *App) currentView() agendaView {
	if a.threeDays.Load() {
		return agendaView{days: true, start: a.viewStart()}
	}
	return agendaView{start: a.viewMonday()}
}

// cachedView is v from the cache; off the loop.
func (a *App) cachedView(v agendaView) (data.Dashboard, bool) {
	if !v.days {
		return a.repo.Cached(v.start)
	}
	return data.Days(v.start, ShownDays, a.repo.Week)
}

// loadView is v from the cache, or else from the server; off the loop.
func (a *App) loadView(v agendaView) (data.Dashboard, bool) {
	if !v.days {
		return a.repo.LoadWeek(a.ctx, v.start)
	}
	seen := map[string]bool{}
	for i := range ShownDays {
		if m := data.MondayOf(data.AddDays(v.start, i)); !seen[m] {
			seen[m] = true
			a.repo.LoadWeek(a.ctx, m)
		}
	}
	return a.cachedView(v)
}

// showView shows v: at once from the cache, then from the server (REQ-DSH-024, REQ-ECH-007).
func (a *App) showView(v agendaView) {
	a.closeDayView()
	if v.days {
		d := v.start
		if d == data.Today(a.now()) {
			d = ""
		}
		a.viewDay.Store(&d)
	} else {
		w := v.start
		if w == a.todayMonday() {
			w = ""
		}
		a.viewWeek.Store(&w)
	}
	a.background(func() func() {
		if d, ok := a.cachedView(v); ok {
			a.post(func() { a.applyView(v, d) })
		}
		d, ok := a.loadView(v)
		if !ok {
			return nil
		}
		return func() { a.applyView(v, d) }
	})
}

// reloadView shows the current view again from the cache.
func (a *App) reloadView() {
	v := a.currentView()
	a.background(func() func() {
		d, ok := a.cachedView(v)
		if !ok {
			return nil
		}
		return func() { a.applyView(v, d) }
	})
}

func (a *App) applyView(v agendaView, d data.Dashboard) {
	if a.currentView() != v {
		return // the user moved on
	}
	a.dashboard, a.hasData, a.dirty = d, true, true
}

// setThreeDays switches the agenda between the week and three days, for the screen's size; a switch
// starts again at today.
func (a *App) setThreeDays(on bool) {
	if a.threeDays.Load() == on {
		return
	}
	a.threeDays.Store(on)
	a.closeDayView()
	empty := ""
	a.viewWeek.Store(&empty)
	a.viewDay.Store(&empty)
	a.reloadView()
}

// moveWeek goes by weeks, or by three days at a time on the Echo Show 5.
func (a *App) moveWeek(by int) {
	v := a.currentView()
	if v.days {
		a.showView(agendaView{days: true, start: data.AddDays(v.start, by*ShownDays)})
		return
	}
	a.showView(agendaView{start: data.AddWeeks(v.start, by)})
}

func (a *App) goToToday() {
	v := a.currentView()
	today := agendaView{start: a.todayMonday()}
	if v.days {
		today = agendaView{days: true, start: data.Today(a.now())}
	}
	if v == today {
		a.closeDayView()
		return
	}
	a.showView(today)
}

// refresh syncs now, forced (REQ-DSH-027).
func (a *App) refresh() {
	if a.syncer != nil {
		a.syncer.Kick(true)
	}
}

// checkDay redraws and reloads when a new day started (REQ-DSH-006).
func (a *App) checkDay() {
	if !a.tracker.IsOutdated() {
		return
	}
	a.tracker.MarkShown()
	a.dirty = true
	a.reloadView() // on the Echo Show 5 the days move along when today was first (REQ-ECH-007)
	a.refresh()
}

// openDayView shows day index of the week, of person only when not "" (REQ-DSH-023).
func (a *App) openDayView(index int, day data.WeekDay, person string) {
	dv := &dayView{index: index, day: day, person: person, touched: time.Now()}
	a.dash.day = dv
	a.watchDayView(dv)
}

func (a *App) closeDayView() { a.dash.day = nil }

// watchDayView closes dv once nobody touched the screen for dayIdle. It uses the monotonic clock: the
// wall clock may be set meanwhile.
func (a *App) watchDayView(dv *dayView) {
	wait := a.dayIdle - time.Since(dv.touched)
	time.AfterFunc(max(wait, 0), func() {
		a.post(func() {
			if a.dash.day != dv {
				return
			}
			if time.Since(dv.touched) >= a.dayIdle {
				a.closeDayView()
				a.dirty = true
				return
			}
			a.watchDayView(dv)
		})
	})
}

// touched notes a touch anywhere on the screen.
func (a *App) touched() {
	if a.dash.day != nil {
		a.dash.day.touched = time.Now()
	}
}

// swipe handles a swipe on the dashboard: weeks over the calendar, pages over the tasks or the day.
func (a *App) swipe(g Gesture) bool {
	if a.view == viewSettings && a.pin == nil && a.upd.offer == nil && a.set.tab == tabTaken &&
		g.At.In(a.set.usersArea) && (g.Kind == SwipeUp || g.Kind == SwipeDown) {
		a.set.usersPage += pageStep(g) // the persons a page at a time (REQ-ECH-019)
		return true
	}
	if a.view != viewHome || a.pin != nil || a.dash.popup != nil || a.dash.expired {
		return false
	}
	switch {
	case g.At.In(a.dash.calArea) && a.dash.day == nil && (g.Kind == SwipeLeft || g.Kind == SwipeRight):
		if g.Kind == SwipeLeft {
			a.moveWeek(1)
		} else {
			a.moveWeek(-1)
		}
	case g.At.In(a.dash.tasksArea) && (g.Kind == SwipeUp || g.Kind == SwipeDown):
		a.dash.taskPage += pageStep(g)
	case a.dash.day != nil && g.At.In(a.dash.dayArea) && (g.Kind == SwipeUp || g.Kind == SwipeDown):
		a.dash.day.page += pageStep(g)
	default:
		return false
	}
	return true
}

func pageStep(g Gesture) int {
	if g.Kind == SwipeUp {
		return 1
	}
	return -1
}

// complete reports t as done; the tile shows the expected outcome until the server answers
// (REQ-DSH-022).
func (a *App) complete(t data.TodoItem) {
	a.dash.popup = nil
	if !data.OffersDoneButton(t) {
		return
	}
	if a.dash.override == nil {
		a.dash.override = map[string]data.TodoState{}
	}
	if t.NeedsApproval {
		a.dash.override[t.ID] = data.Waiting
	} else {
		a.dash.override[t.ID] = data.Done
	}
	a.background(func() func() {
		res := a.repo.Complete(a.ctx, t.ID)
		var d data.Dashboard
		var ok bool
		v := a.currentView()
		if res == data.CompletedDone || res == data.CompletedWaiting {
			d, ok = a.cachedView(v)
		}
		return func() {
			delete(a.dash.override, t.ID)
			if ok {
				a.applyView(v, d)
			}
			if msg := data.MessageAfter(res); msg != "" {
				a.showToast(msg)
			}
			a.dirty = true
		}
	})
}

// showToast shows msg at the foot of the screen for toastTime (REQ-ECH-017).
func (a *App) showToast(msg string) {
	a.dash.toastGen++
	gen := a.dash.toastGen
	a.dash.toast = msg
	time.AfterFunc(a.toastTime, func() {
		a.post(func() {
			if a.dash.toastGen == gen {
				a.dash.toast = ""
				a.dirty = true
			}
		})
	})
}

// sessionExpired forgets the rejected token and says so; the cached data stays (REQ-DSH-012).
func (a *App) sessionExpired() {
	if a.settings.Token == "" {
		return
	}
	a.settings.Token = ""
	a.saveSettings()
	a.creds.Store(&credentials{url: a.settings.ServerURL})
	if a.syncStop != nil {
		a.syncStop()
		a.syncStop, a.syncer = nil, nil
	}
	a.dash.expired = true
	a.dirty = true
	a.publishGlance() // logged out: removed (REQ-ECH-021)
	a.clearVoice()    // and the voice login (REQ-ECH-040)
	a.clearAccess()   // and the access file: SSH goes off (REQ-ECH-060)
	a.clearGuidance() // and what was to be done now, with waiting announcements (REQ-ECH-070)
}

func (a *App) closeExpired() {
	a.dash.expired = false
	a.withPin(func() { a.showSettings(tabConnectie) })
}

// spin keeps redrawing the refresh spinner while a sync runs.
func (a *App) spin() {
	if a.dash.spinning {
		return
	}
	a.dash.spinning = true
	time.AfterFunc(spinInterval, func() {
		a.post(func() {
			a.dash.spinning = false
			if a.syncState == syncer.Syncing {
				a.dirty = true
				a.spin()
			}
		})
	})
}

// visibleTodos are today's tasks of the persons shown, with the outcome of a tap not yet answered.
func (a *App) visibleTodos() []data.TodoItem {
	var out []data.TodoItem
	for _, t := range a.dashboard.Todo {
		if t.PersonID != nil {
			if on, ok := a.settings.UserEnabled[*t.PersonID]; ok && !on {
				continue // hidden in the settings (REQ-DSH-016)
			}
		}
		switch st, ok := a.dash.override[t.ID]; {
		case ok && st == data.Done:
			t.Completed, t.WaitingForApproval = true, false
		case ok && st == data.Waiting:
			t.WaitingForApproval = true
		}
		out = append(out, t)
	}
	return out
}

// personLabel is the colour label of a task's person: the task's own, else the one the settings know.
func (a *App) personLabel(t data.TodoItem) string {
	return labelOf(t.ProfileColor, t.PersonID, a.settings.UserColors)
}

// drawHome is the dashboard: the tasks on the left, the agenda or a day on the right.
func (a *App) drawHome(c *ui.Canvas, th ui.Theme) {
	b := c.Bounds()
	c.Fill(b, th.Background)
	in := b.Inset(edge)
	leftW := (in.Dx() - panelGap) / 4
	if compact(b) {
		leftW = (in.Dx() - panelGap) / 3 // a third for the tasks on the Echo Show 5 (REQ-ECH-019)
	}
	left := image.Rect(in.Min.X, in.Min.Y, in.Min.X+leftW, in.Max.Y)
	right := image.Rect(left.Max.X+panelGap, in.Min.Y, in.Max.X, in.Max.Y)
	c.RoundRect(left, 16, th.Panel)
	c.RoundRect(right, 16, th.Panel)
	a.drawTasks(c, th, left)
	if a.dash.day != nil {
		a.drawDayView(c, th, right)
	} else {
		a.drawAgenda(c, th, right)
	}
	if a.loggedIn() && !a.hasData {
		body := image.Rect(right.Min.X, right.Min.Y+panelHead, right.Max.X, right.Max.Y)
		c.TextIn(body, ui.Regular, 26, ui.Center, msgConnecting, th.TextMuted)
	}
}

// panelHeader draws a panel's teal header bar, as the tablet's header_todo and header_calendar, and
// returns it.
func panelHeader(c *ui.Canvas, th ui.Theme, panel image.Rectangle) image.Rectangle {
	bar := image.Rect(panel.Min.X, panel.Min.Y, panel.Max.X, panel.Min.Y+panelHead)
	c.RoundRect(bar, 16, th.Header)
	c.Fill(image.Rect(bar.Min.X, bar.Min.Y+16, bar.Max.X, bar.Max.Y), th.Header) // square at the bottom
	return bar
}

// navButton is a button on a header bar, as the tablet's cal_nav_button_background: translucent
// white with a white edge.
func navButton(c *ui.Canvas, th ui.Theme, id string, r image.Rectangle, label string, action func()) {
	c.RoundRect(r, 8, color.RGBA{0xff, 0xff, 0xff, 0x33})
	c.RoundRect(r.Inset(1), 7, th.Header)
	c.RoundRect(r.Inset(1), 7, color.RGBA{0xff, 0xff, 0xff, 0x1a})
	c.TextIn(r, ui.Bold, 22, ui.Center, label, th.OnHeader)
	c.OnTap(id, r, action)
}

func (a *App) drawTasks(c *ui.Canvas, th ui.Theme, r image.Rectangle) {
	bar := panelHeader(c, th, r)
	c.TextIn(bar, ui.Bold, 28, ui.Center, "Taken", th.OnHeader)
	btn := image.Rect(r.Max.X-12-56, r.Min.Y+8, r.Max.X-12, r.Min.Y+64)
	c.Symbol("settings", center(btn), 32, th.OnHeader)
	c.OnTap("settings", btn, a.openSettings)
	a.drawStatus(c, th, image.Rect(r.Min.X+12, btn.Min.Y, r.Min.X+12+56, btn.Max.Y)) // top left, as on the tablet

	list := image.Rect(r.Min.X+12, r.Min.Y+panelHead+12, r.Max.X-12, r.Max.Y-12)
	list = a.drawGuidCards(c, th, list) // 'now' on top (REQ-DSH-060)
	a.dash.tasksArea = list
	items := a.visibleTodos()
	per, pages, page := paginate(len(items), list.Dy(), tileH+tileGap, &a.dash.taskPage)
	for i, t := range items[page*per : min(len(items), (page+1)*per)] {
		y := list.Min.Y + i*(tileH+tileGap)
		a.drawTile(c, th, image.Rect(list.Min.X, y, list.Max.X, y+tileH), t)
	}
	drawDots(c, th, list, pages, page)
}

// paginate fits n rows of rowH in height, with room for the page dots when they don't fit at once, and
// keeps *page in range.
func paginate(n, height, rowH int, page *int) (per, pages, p int) {
	per = max(1, height/rowH)
	if n > per {
		per = max(1, (height-dotsH)/rowH)
	}
	pages = max(1, (n+per-1)/per)
	*page = min(max(*page, 0), pages-1)
	return per, pages, *page
}

// drawDots shows which page is on screen at the foot of r, when there is more than one (REQ-ECH-018).
func drawDots(c *ui.Canvas, th ui.Theme, r image.Rectangle, pages, page int) {
	if pages < 2 {
		return
	}
	y := r.Max.Y - dotsH/2
	for i := range pages {
		col := th.ControlBorder
		if i == page {
			col = th.Primary
		}
		c.Circle(image.Pt(r.Min.X+r.Dx()/2+(2*i-pages+1)*12, y), 5, col)
	}
}

func (a *App) drawTile(c *ui.Canvas, th ui.Theme, r image.Rectangle, t data.TodoItem) {
	state := data.State(t)
	bg, fg, sub := th.Tile, th.Text, th.TextMuted
	switch {
	case state == data.Done:
		bg, fg, sub = th.TileDone, th.Text, th.Text // REQ-DSH-044: readable, done by strikethrough and thumbs-up
	default:
		if cb, ct, ok := palette.Chip(a.personLabel(t), th.Dark); ok {
			bg, fg, sub = cb, ct, ct
		}
	}
	c.Outline(r, ui.Radius, 2, th.TileBorder, bg)
	c.Icon(t.Icon, image.Pt(r.Min.X+10+24, r.Min.Y+r.Dy()/2), 32, fg)

	text := image.Rect(r.Min.X+10+48+10, r.Min.Y+8, r.Max.X-10, r.Max.Y-8)
	if state == data.Done {
		text.Max.X -= 44
		c.Symbol("thumb_up", image.Pt(r.Max.X-10-20, r.Min.Y+r.Dy()/2), 30, th.Primary)
	}
	desc := t.Description
	if state == data.Waiting {
		desc = data.WaitingLabel
	}
	title := text
	if desc != "" {
		title.Max.Y = text.Min.Y + text.Dy()/2 + 2
	}
	c.TextIn(title, ui.Bold, 22, ui.Left, t.Title, fg)
	if state == data.Done {
		w := min(ui.TextWidth(ui.Bold, 22, ui.Fit(ui.Bold, 22, t.Title, title.Dx())), title.Dx())
		my := title.Min.Y + title.Dy()/2
		c.Fill(image.Rect(title.Min.X, my, title.Min.X+w, my+2), fg)
	}
	if desc != "" {
		line := image.Rect(text.Min.X, title.Max.Y, text.Max.X, text.Max.Y)
		if state == data.Waiting {
			c.Symbol("hourglass_top", image.Pt(line.Min.X+9, line.Min.Y+line.Dy()/2), 18, sub)
			line.Min.X += 24
		}
		c.TextIn(line, ui.Regular, 18, ui.Left, desc, sub)
	}
	if state != data.Done {
		c.OnTap("task:"+t.ID, r, func() { a.dash.popup = &t })
	}
}

// drawStatus shows the connection in r: a spinner while refreshing, a tappable icon while offline
// (REQ-DSH-027).
func (a *App) drawStatus(c *ui.Canvas, th ui.Theme, r image.Rectangle) {
	if !a.loggedIn() && a.syncer == nil && a.syncState != syncer.Offline {
		return
	}
	switch a.syncState {
	case syncer.Offline:
		c.Symbol("cloud_off", center(r), 32, th.OnHeader)
		c.OnTap("connection", r, a.refresh)
	case syncer.Syncing:
		step := int(time.Now().UnixMilli()/int64(spinInterval/time.Millisecond)) % 8
		p := center(r)
		for i := range 8 {
			a := float64(i)*math.Pi/4 - math.Pi/2
			col := th.OnHeader
			col.A = uint8(60 + 195*((i-step+8)%8)/7)
			c.Circle(image.Pt(p.X+int(12*math.Cos(a)), p.Y+int(12*math.Sin(a))), 3, col)
		}
	}
}

func (a *App) drawAgenda(c *ui.Canvas, th ui.Theme, r image.Rectangle) {
	bar := panelHeader(c, th, r)
	c.TextIn(image.Rect(bar.Min.X+20, bar.Min.Y, bar.Max.X, bar.Max.Y), ui.Bold, 28, ui.Left, "Agenda", th.OnHeader)
	x := r.Max.X - 12
	for _, b := range []struct {
		id, label string
		do        func()
	}{
		{"week-next", "▶", func() { a.moveWeek(1) }},
		{"week-today", "Vandaag", a.goToToday},
		{"week-prev", "◀", func() { a.moveWeek(-1) }},
	} {
		w := max(64, ui.TextWidth(ui.Bold, 22, b.label)+40)
		br := image.Rect(x-w, r.Min.Y+12, x, r.Min.Y+60)
		navButton(c, th, b.id, br, b.label, b.do)
		x = br.Min.X - 8
	}

	grid := image.Rect(r.Min.X+12, r.Min.Y+panelHead+12, r.Max.X-12, r.Max.Y-12)
	a.dash.calArea = grid
	if !a.hasData {
		return
	}
	a.drawWeek(c, th, grid)
}

// drawWeek is the week calendar: a column of names, then a column per day; a header row, then a row
// per person (REQ-DSH-020).
func (a *App) drawWeek(c *ui.Canvas, th ui.Theme, g image.Rectangle) {
	d := a.dashboard
	today := a.tracker.MarkShown()
	n := min(7, len(d.WeekDays)) // three on the Echo Show 5 (REQ-ECH-007)
	unit := float64(g.Dx()) / (float64(n) + 0.8)
	colX := func(i int) int { return g.Min.X + int(unit*0.8+unit*float64(i)) } // i = 0 .. n
	const headH = 64
	rowH := g.Dy() - headH
	if n := len(d.Calendar); n > 0 {
		rowH /= n
	}
	cell := func(r image.Rectangle, bg color.RGBA) {
		c.Fill(r, th.CalBorder)
		c.Fill(r.Inset(1), bg)
	}

	cell(image.Rect(g.Min.X, g.Min.Y, colX(0), g.Min.Y+headH), th.CalHeader)
	for i, day := range d.WeekDays[:n] {
		r := image.Rect(colX(i), g.Min.Y, colX(i+1), g.Min.Y+headH)
		bg, fg := th.CalHeader, th.Text
		if day.ISO == today {
			bg, fg = th.CalTodayHeader, th.CalTodayText
		}
		cell(r, bg)
		c.TextIn(image.Rect(r.Min.X+4, r.Min.Y+6, r.Max.X-4, r.Min.Y+headH/2+2), ui.Bold, 18, ui.Center, day.Day, fg)
		c.TextIn(image.Rect(r.Min.X+4, r.Min.Y+headH/2, r.Max.X-4, r.Max.Y-6), ui.Regular, 16, ui.Center, day.Date, fg)
		c.OnTap("day:"+strconv.Itoa(i), r, func() { a.openDayView(i, day, "") })
	}

	lh := ui.LineHeight(ui.Bold, 18)
	for p, person := range d.Calendar {
		y := g.Min.Y + headH + p*rowH
		name := image.Rect(g.Min.X, y, colX(0), y+rowH)
		cell(name, th.CalName)
		lines := ui.Wrap(ui.Bold, 18, person.Name, name.Dx()-16, max(1, (rowH-8)/lh))
		top := name.Min.Y + (name.Dy()-len(lines)*lh)/2
		for j, l := range lines {
			c.TextIn(image.Rect(name.Min.X+8, top+j*lh, name.Max.X-8, top+(j+1)*lh), ui.Bold, 18, ui.Left, l, th.Text)
		}
		for i, day := range d.WeekDays[:n] {
			r := image.Rect(colX(i), y, colX(i+1), y+rowH)
			bg := th.CalCell
			if day.ISO == today {
				bg = th.CalTodayCell
			}
			cell(r, bg)
			drawChips(c, th, r.Inset(4), person.EventsForDay(i))
			c.OnTap("cell:"+strconv.Itoa(p)+":"+strconv.Itoa(i), r, func() { a.openDayView(i, day, person.Name) })
		}
	}
}

// chipColors are an agenda item's colours: its colour label's, or grey without one.
func chipColors(it data.CalendarItem, dark bool) (bg, fg color.RGBA) {
	if bg, fg, ok := palette.Chip(palette.ResolveLabel(it.Color, it.ColorLabel), dark); ok {
		return bg, fg
	}
	return palette.DefaultChip(dark)
}

// drawChips puts a cell's items in r as chips of up to three lines, as many as fit, and returns how
// many it drew. A chip gets fewer lines, the last one cut short with '…', rather than be left out when
// its three lines don't fit (REQ-DSH-020).
func drawChips(c *ui.Canvas, th ui.Theme, r image.Rectangle, items []data.CalendarItem) int {
	const size = 15
	lh := ui.LineHeight(ui.Regular, size)
	y := r.Min.Y
	for n, it := range items {
		room := (r.Max.Y - y - 8) / lh
		if room < 1 {
			return n
		}
		lines := ui.Wrap(ui.Regular, size, it.Text, r.Dx()-12, min(3, room))
		h := len(lines)*lh + 8
		bg, fg := chipColors(it, th.Dark)
		edge := fg
		edge.A = 0x66 // a thin border, so a chip stays visible on today's column (REQ-DSH-020)
		chip := image.Rect(r.Min.X, y, r.Max.X, y+h)
		c.RoundRect(chip, 4, bg)
		c.Outline(chip, 4, 1, edge, bg)
		for j, l := range lines {
			c.TextIn(image.Rect(r.Min.X+6, y+4+j*lh, r.Max.X-6, y+4+(j+1)*lh), ui.Regular, size, ui.Left, l, fg)
		}
		y += h + 2
	}
	return len(items)
}

// drawDayView is one day's items with a clock each (REQ-DSH-023).
func (a *App) drawDayView(c *ui.Canvas, th ui.Theme, r image.Rectangle) {
	dv := a.dash.day
	panelHeader(c, th, r)
	back := image.Rect(r.Min.X+12, r.Min.Y+12, r.Min.X+12+160, r.Min.Y+60)
	navButton(c, th, "day-back", back, "← Terug", a.closeDayView)
	c.TextIn(image.Rect(back.Max.X+20, r.Min.Y, r.Max.X-20, r.Min.Y+panelHead), ui.Bold, 28, ui.Left, data.DayTitle(dv.day), th.OnHeader)

	list := image.Rect(r.Min.X+12, r.Min.Y+panelHead+12, r.Max.X-12, r.Max.Y-12)
	a.dash.dayArea = list
	events := data.DayEvents(a.dashboard.Calendar, dv.index, dv.person)
	if len(events) == 0 {
		c.TextIn(image.Rect(list.Min.X, list.Min.Y+48, list.Max.X, list.Min.Y+96), ui.Regular, 22, ui.Center, msgNoItems, th.TextMuted)
		return
	}
	rowH, clock := dayRowH, 44
	if compact(c.Bounds()) {
		rowH, clock = dayRowH5, 36 // three rows a page on the Echo Show 5 (REQ-ECH-019)
	}
	per, pages, page := paginate(len(events), list.Dy(), rowH+1, &dv.page)
	for i, e := range events[page*per : min(len(events), (page+1)*per)] {
		y := list.Min.Y + i*(rowH+1)
		if i > 0 {
			c.Fill(image.Rect(list.Min.X, y-1, list.Max.X, y), th.Divider)
		}
		row := image.Rect(list.Min.X, y, list.Max.X, y+rowH)
		bg, fg := chipColors(e.Item, th.Dark)
		c.RoundRect(row, ui.Radius, bg)
		mid := row.Min.Y + row.Dy()/2
		if e.Item.HasStartTime() {
			c.Clock(image.Pt(row.Min.X+16+clock, mid), clock, e.Item.StartTime, th)
		}
		x := row.Min.X + 16 + 2*clock + 16
		c.TextIn(image.Rect(x, row.Min.Y, x+120, row.Max.Y), ui.Bold, 20, ui.Left, e.Person, fg)
		x += 120 + 16
		suffix := e.Item.DigitalTimeSuffix()
		sw := 0
		if suffix != "" {
			sw = ui.TextWidth(ui.Regular, 16, " "+suffix)
		}
		title := ui.Fit(ui.Bold, 24, e.Item.DisplayTitle(), row.Max.X-16-x-sw)
		c.TextIn(image.Rect(x, row.Min.Y, row.Max.X-16, row.Max.Y), ui.Bold, 24, ui.Left, title, fg)
		if suffix != "" {
			sx := x + ui.TextWidth(ui.Bold, 24, title)
			c.TextIn(image.Rect(sx, row.Min.Y+4, row.Max.X-16, row.Max.Y), ui.Regular, 16, ui.Left, " "+suffix, fg) // REQ-DSH-044: readable on the item's colour
		}
	}
	drawDots(c, th, list, pages, page)
}

// drawTaskPopup is an open task with 'Ik heb het gedaan'; a waiting one says it waits (REQ-DSH-022,
// REQ-DSH-026). A tap beside it closes it.
func (a *App) drawTaskPopup(c *ui.Canvas, th ui.Theme, t data.TodoItem) {
	c.ClearHits()
	b := c.Bounds()
	c.Fill(b, th.Overlay)
	c.OnTap("popup-outside", b, func() { a.dash.popup = nil })
	offers := data.OffersDoneButton(t)
	h := 460
	if !offers {
		h = 340
	}
	h = min(h, b.Dy()-2*edge) // lower on the Echo Show 5 (REQ-ECH-019)
	card := image.Rect(b.Dx()/2-300, b.Dy()/2-h/2, b.Dx()/2+300, b.Dy()/2+h/2)
	c.RoundRect(card, 20, th.Panel)
	c.OnTap("popup", card, func() {})
	closeR := image.Rect(card.Max.X-16-64, card.Min.Y+16, card.Max.X-16, card.Min.Y+16+64)
	c.Cross(closeR, 22, 3, th.TextMuted)
	c.OnTap("popup-close", closeR, func() { a.dash.popup = nil })

	c.Icon(t.Icon, image.Pt(card.Min.X+card.Dx()/2, card.Min.Y+80), 72, th.Text)
	c.TextIn(image.Rect(card.Min.X+32, card.Min.Y+132, card.Max.X-32, card.Min.Y+180), ui.Bold, 30, ui.Center, t.Title, th.Text)
	desc := t.Description
	if !offers {
		desc = data.WaitingMessage
	}
	lh := ui.LineHeight(ui.Regular, 22)
	lines := 4
	if offers {
		lines = max(1, min(lines, (card.Max.Y-32-72-8-(card.Min.Y+196))/lh)) // clear of the button
	}
	for j, l := range ui.Wrap(ui.Regular, 22, desc, card.Dx()-64, lines) {
		y := card.Min.Y + 196 + j*lh
		c.TextIn(image.Rect(card.Min.X+32, y, card.Max.X-32, y+lh), ui.Regular, 22, ui.Center, l, th.TextMuted)
	}
	if offers {
		btn := image.Rect(card.Min.X+60, card.Max.Y-32-72, card.Max.X-60, card.Max.Y-32)
		c.Button(th, "done", btn, msgDone, true, true, func() { a.complete(t) })
	}
}

// drawExpired is the popup after the server refused the token (REQ-DSH-012).
func (a *App) drawExpired(c *ui.Canvas, th ui.Theme) {
	c.ClearHits()
	b := c.Bounds()
	c.Fill(b, th.Overlay)
	card := image.Rect(b.Dx()/2-280, b.Dy()/2-150, b.Dx()/2+280, b.Dy()/2+150)
	c.RoundRect(card, 20, th.Panel)
	c.TextIn(image.Rect(card.Min.X+32, card.Min.Y+28, card.Max.X-32, card.Min.Y+80), ui.Bold, 30, ui.Center, msgSessionTitle, th.Text)
	lh := ui.LineHeight(ui.Regular, 22)
	for j, l := range ui.Wrap(ui.Regular, 22, msgSessionExpired, card.Dx()-64, 3) {
		y := card.Min.Y + 96 + j*lh
		c.TextIn(image.Rect(card.Min.X+32, y, card.Max.X-32, y+lh), ui.Regular, 22, ui.Center, l, th.TextMuted)
	}
	btn := image.Rect(card.Min.X+120, card.Max.Y-32-64, card.Max.X-120, card.Max.Y-32)
	c.Button(th, "expired-close", btn, "Sluiten", true, true, a.closeExpired)
}

// drawToast is a message in a bar at the foot of the screen (REQ-ECH-017).
func drawToast(c *ui.Canvas, msg string) {
	b := c.Bounds()
	w := min(ui.TextWidth(ui.Regular, 22, msg)+64, b.Dx()-2*edge)
	r := image.Rect(b.Dx()/2-w/2, b.Max.Y-edge-24-64, b.Dx()/2+w/2, b.Max.Y-edge-24)
	c.RoundRect(r, 32, color.RGBA{0x32, 0x32, 0x32, 0xff})
	c.TextIn(r.Inset(24), ui.Regular, 22, ui.Center, msg, color.RGBA{0xff, 0xff, 0xff, 0xff})
}

// compact is true on a screen as low as the Echo Show 5's, where the Echo Show 8's layout doesn't fit
// (REQ-ECH-019).
func compact(b image.Rectangle) bool { return b.Dy() < 600 }

func center(r image.Rectangle) image.Point { return r.Min.Add(r.Size().Div(2)) }
