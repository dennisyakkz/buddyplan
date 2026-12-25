package app

import (
	"bytes"
	"context"
	"fmt"
	"image"
	"image/color"
	_ "image/jpeg" // step photos
	_ "image/png"
	"log"
	"sort"
	"strconv"
	"time"

	xdraw "golang.org/x/image/draw"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/api"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/palette"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/ui"
)

// Task guidance on the Echo Show (REQ-DSH-060 .. 063): the card on top of the tasks, the full 'now'
// screen, the steps, 'Later', 'Lukt het?', 'Lukt niet' and the compliment.

const (
	GuidancePoll    = 5 * time.Second // how often the app asks for 'now' (REQ-BE-187)
	guidanceTick    = time.Second     // timers, pulses and the compliment
	PulseTime       = 4 * time.Second // the card or screen pulses this long at a 'now' or reminder
	ComplimentTime  = 2 * time.Second
	guidCardH       = 112
	maxPhotoBytes   = 6 << 20
	serverTimeShape = "2006-01-02T15:04:05.999999999"
)

// The texts of task guidance.
const (
	msgStart        = "Start"
	msgReady        = "Klaar"
	msgLater        = "Later"
	msgCant         = "Lukt niet"
	msgBusy         = "Ja, ik ben bezig"
	msgAreYou       = "Lukt het?"
	msgHelpAsk      = "Zal ik je helpen?"
	msgYes          = "Ja"
	msgNo           = "Nee"
	msgToCaregiver  = "Je begeleider krijgt een bericht"
	msgHelpVoice    = "Vraag je buddy om hulp: zeg het wekwoord en vertel wat er niet lukt."
	msgPick         = "Wat ga je nu doen?"
	msgLaterAgainFm = "Over %d minuten weer"
	msgComingFm     = "%s komt helpen"
	msgNextFm       = "Daarna: %s"
	msgStepFm       = "Stap %d van %d"
)

type compliment struct {
	person int
	text   string
	until  time.Time
}

type guidUI struct {
	view    api.Guidance
	has     bool
	busy    bool
	gen     int
	acting  bool
	signals map[int]int          // the last signal seen per person
	pulse   map[int]time.Time    // until when a person's card or screen pulses
	seen    map[string]time.Time // when an occurrence was first 'now' here, for the order of full screens
	open    int                  // the person whose full screen was opened on request; 0 for none
	asked   map[int]bool         // 'Zal ik je helpen?' shown for the person
	praise  *compliment
	spoken  string          // the step last read out
	fired   map[string]bool // timer steps already moved on from here
	photos  map[string]image.Image
	fetches map[string]bool
}

func (g *guidUI) init() {
	if g.signals == nil {
		g.signals, g.pulse, g.seen = map[int]int{}, map[int]time.Time{}, map[string]time.Time{}
		g.asked, g.fired = map[int]bool{}, map[string]bool{}
		g.photos, g.fetches = map[string]image.Image{}, map[string]bool{}
	}
}

func occKey(p int, o *api.Occurrence) string {
	return strconv.Itoa(p) + ":" + strconv.Itoa(o.TaskID) + ":" + o.Date
}

func parseServerTime(s string) (time.Time, bool) {
	if s == "" {
		return time.Time{}, false
	}
	t, err := time.ParseInLocation(serverTimeShape, s, time.Local)
	return t, err == nil
}

// startGuidance runs the timers of task guidance until ctx ends.
func (a *App) startGuidance(ctx context.Context) {
	a.guid.init()
	go func() {
		tick := time.NewTicker(guidanceTick)
		defer tick.Stop()
		var n int
		for {
			select {
			case <-ctx.Done():
				return
			case <-tick.C:
				n++
				poll := n%int(GuidancePoll/guidanceTick) == 1
				a.post(func() {
					a.guidanceTick()
					if poll {
						a.refreshGuidance()
						a.refreshAnnouncements()
					}
				})
			}
		}
	}()
}

// refreshGuidance asks the server for 'now'.
func (a *App) refreshGuidance() {
	g := &a.guid
	if g.busy || !a.loggedIn() {
		return
	}
	g.busy = true
	gen := g.gen
	a.background(func() func() {
		ctx, cancel := context.WithTimeout(a.ctx, 20*time.Second)
		got, err := a.client.Guidance(ctx)
		cancel()
		return func() { a.guidanceAnswered(gen, got, err) }
	})
}

func (a *App) guidanceAnswered(gen int, got api.Guidance, err error) {
	g := &a.guid
	g.busy = false
	if gen != g.gen || !a.loggedIn() {
		return
	}
	if err != nil {
		log.Printf("app: guidance: %v", err) // the last answer stays on screen
		return
	}
	if g.has && got.Revision == g.view.Revision {
		return
	}
	a.applyGuidance(got)
}

// applyGuidance takes a new answer: signals pulse, new 'now's are timed, photos are fetched.
func (a *App) applyGuidance(got api.Guidance) {
	g := &a.guid
	g.init()
	now := a.now()
	first := !g.has
	for _, p := range got.Persons {
		if last, ok := g.signals[p.PersonID]; ok && p.Signal > last || !ok && !first && p.Signal > 0 {
			g.pulse[p.PersonID] = now.Add(PulseTime) // REQ-DSH-060: at a 'now' and each reminder
		}
		g.signals[p.PersonID] = p.Signal
		if p.Now != nil {
			if _, ok := g.seen[occKey(p.PersonID, p.Now)]; !ok {
				g.seen[occKey(p.PersonID, p.Now)] = now
			}
			if p.Now.Cant == nil || *p.Now.Cant != "offered" {
				delete(g.asked, p.PersonID)
			}
			for _, s := range p.Now.Steps {
				if s.PhotoURL != nil {
					a.fetchPhoto(*s.PhotoURL)
				}
			}
		} else {
			delete(g.asked, p.PersonID)
			if g.open == p.PersonID && len(p.Choices) == 0 {
				g.open = 0
			}
		}
	}
	if len(got.Persons) > 0 || len(g.view.Persons) > 0 {
		a.dirty = true // nothing to draw when no one is guided, before or now
	}
	g.view, g.has = got, true
}

// clearGuidance forgets everything of the last login.
func (a *App) clearGuidance() {
	a.guid = guidUI{gen: a.guid.gen + 1}
	a.guid.init()
	a.clearAnnouncements()
}

// guidPersons are the persons the dashboard shows (REQ-DSH-016), in the server's order.
func (a *App) guidPersons() []api.GuidancePerson {
	var out []api.GuidancePerson
	for _, p := range a.guid.view.Persons {
		if on, ok := a.settings.UserEnabled[p.PersonID]; ok && !on {
			continue
		}
		out = append(out, p)
	}
	return out
}

// fullPerson is whose full 'now' screen is up, if any: one opened on request, else the persons with
// 'full screen, automatically', the one that became 'now' first first (REQ-DSH-060).
func (a *App) fullPerson() (api.GuidancePerson, bool) {
	g := &a.guid
	var auto []api.GuidancePerson
	for _, p := range a.guidPersons() {
		if g.praise != nil && g.praise.person == p.PersonID {
			return p, true
		}
		if p.Now == nil && len(p.Choices) == 0 {
			continue
		}
		if g.open == p.PersonID {
			return p, true
		}
		if p.Settings.NowDisplay == "full" && p.Settings.NowAuto {
			auto = append(auto, p)
		}
	}
	if len(auto) == 0 {
		return api.GuidancePerson{}, false
	}
	at := func(p api.GuidancePerson) time.Time {
		if p.Now != nil {
			return g.seen[occKey(p.PersonID, p.Now)]
		}
		return time.Time{}
	}
	sort.SliceStable(auto, func(i, j int) bool { return at(auto[i]).Before(at(auto[j])) })
	return auto[0], true
}

// guidanceTick moves a timer step on when its time is up, ends the compliment and the pulses.
func (a *App) guidanceTick() {
	g := &a.guid
	now := a.now()
	if g.praise != nil && !now.Before(g.praise.until) {
		g.praise = nil
		a.dirty = true
	}
	for pid, until := range g.pulse {
		if !now.Before(until) {
			delete(g.pulse, pid)
			a.dirty = true
		}
	}
	if p, ok := a.fullPerson(); ok && a.view == viewHome {
		if st, ok := currentStep(p.Now); ok {
			key := occKey(p.PersonID, p.Now) + ":" + strconv.Itoa(*p.Now.CurrentStep)
			if g.spoken != key {
				g.spoken = key
				a.speakStep(st) // REQ-ECH-070: read out as it is shown
			}
		}
	}
	for _, p := range a.guidPersons() {
		o := p.Now
		st, ok := currentStep(o)
		if !ok || st.TimerSeconds == nil {
			continue
		}
		a.dirty = true // the countdown
		started, ok := parseServerTime(o.StepStartedAt)
		key := occKey(p.PersonID, o) + ":" + strconv.Itoa(*o.CurrentStep)
		if ok && !g.fired[key] && !now.Before(started.Add(time.Duration(*st.TimerSeconds)*time.Second)) {
			g.fired[key] = true // REQ-DSH-061: the step goes on by itself, with a sound
			a.playSound("timer")
			a.act(p, "step")
		}
	}
}

// currentStep is the step on screen of a task gone through step by step.
func currentStep(o *api.Occurrence) (api.Step, bool) {
	if o == nil || o.StepMode != "steps" || o.CurrentStep == nil || *o.CurrentStep >= len(o.Steps) || o.State != "started" {
		return api.Step{}, false
	}
	return o.Steps[*o.CurrentStep], true
}

// act sends an action on the person's 'now' and shows its outcome.
func (a *App) act(p api.GuidancePerson, action string) {
	a.actOn(p, p.Now, action)
}

func (a *App) actOn(p api.GuidancePerson, o *api.Occurrence, action string) {
	g := &a.guid
	if o == nil || g.acting {
		return
	}
	g.acting = true
	gen := g.gen
	if action == "step" && o.CurrentStep != nil && *o.CurrentStep < len(o.Steps)-1 {
		next := *o.CurrentStep + 1 // shown at once; the server's answer follows
		o.CurrentStep = &next
		o.StepStartedAt = a.now().Format(serverTimeShape)
	}
	taskID, date := o.TaskID, o.Date
	a.background(func() func() {
		ctx, cancel := context.WithTimeout(a.ctx, 20*time.Second)
		res, err := a.client.GuidanceAction(ctx, taskID, action, date)
		cancel()
		return func() {
			g.acting = false
			if gen != g.gen {
				return
			}
			if err != nil {
				log.Printf("app: guidance %s: %v", action, err)
				a.showToast(msgFailed)
			} else {
				a.afterAction(p, action, res)
			}
			a.refreshGuidance()
			a.refresh() // the task list too
		}
	})
}

const msgFailed = "Dat lukte niet, probeer het nog eens"

func (a *App) afterAction(p api.GuidancePerson, action string, res api.ActionResult) {
	g := &a.guid
	switch {
	case res.Status == "done" || res.Status == "waiting":
		g.praise = &compliment{person: p.PersonID, text: complimentText(p.Settings.Tone, p.Name), until: a.now().Add(ComplimentTime)}
		if g.open == p.PersonID {
			g.open = 0
		}
		delete(g.asked, p.PersonID)
		a.playSound("done")
	case action == "later":
		if g.open == p.PersonID {
			g.open = 0
		}
		a.showToast(fmt.Sprintf(msgLaterAgainFm, res.Minutes))
	case action == "decline":
		delete(g.asked, p.PersonID)
		if g.open == p.PersonID {
			g.open = 0
		}
		a.showToast(msgToCaregiver)
	case action == "cant":
		g.asked[p.PersonID] = true
	case action == "help":
		delete(g.asked, p.PersonID)
		if p.Now != nil && len(p.Now.Steps) > 0 && p.Now.CurrentStep == nil {
			defer a.act(p, "start") // help goes through the steps (REQ-DSH-062)
		}
	}
}

// complimentText is the compliment in the profile's tone (REQ-DSH-063).
func complimentText(tone, name string) string {
	switch tone {
	case "direct":
		return "Top, klaar!"
	case "speels":
		return "Joepie, " + name + "! Weer een ster erbij!"
	}
	return "Goed gedaan, " + name + "!"
}

// fetchPhoto loads a step photo once.
func (a *App) fetchPhoto(url string) {
	g := &a.guid
	if _, ok := g.photos[url]; ok || g.fetches[url] {
		return
	}
	g.fetches[url] = true
	gen := g.gen
	a.background(func() func() {
		ctx, cancel := context.WithTimeout(a.ctx, 30*time.Second)
		b, err := a.client.Fetch(ctx, url, maxPhotoBytes)
		cancel()
		var img image.Image
		if err == nil {
			img, _, err = image.Decode(bytes.NewReader(b))
		}
		return func() {
			delete(g.fetches, url)
			if gen != g.gen {
				return
			}
			if err != nil {
				log.Printf("app: step photo: %v", err)
				g.photos[url] = nil // no second try; the step shows its text
				return
			}
			g.photos[url] = img
			a.dirty = true
		}
	})
}

// --- drawing ---------------------------------------------------------------------------------------

func (a *App) personColors(th ui.Theme, pid int) (bg, fg color.RGBA) {
	if cb, ct, ok := palette.Chip(labelOf("", &pid, a.settings.UserColors), th.Dark); ok {
		return cb, ct
	}
	return th.Tile, th.Text
}

func (a *App) pulsing(pid int) bool {
	until, ok := a.guid.pulse[pid]
	return ok && a.now().Before(until)
}

// guidCards are the persons that get a card on top of the tasks.
func (a *App) guidCards() []api.GuidancePerson {
	var out []api.GuidancePerson
	for _, p := range a.guidPersons() {
		if p.Now != nil || len(p.Choices) > 0 || len(p.Coming) > 0 {
			out = append(out, p)
		}
	}
	return out
}

// drawGuidCards draws the cards in list from the top and returns the room left for the tasks.
func (a *App) drawGuidCards(c *ui.Canvas, th ui.Theme, list image.Rectangle) image.Rectangle {
	y := list.Min.Y
	for _, p := range a.guidCards() {
		if y+guidCardH > list.Max.Y-tileH {
			break
		}
		a.drawGuidCard(c, th, image.Rect(list.Min.X, y, list.Max.X, y+guidCardH), p)
		y += guidCardH + tileGap
	}
	return image.Rect(list.Min.X, y, list.Max.X, list.Max.Y)
}

func (a *App) drawGuidCard(c *ui.Canvas, th ui.Theme, r image.Rectangle, p api.GuidancePerson) {
	bg, fg := a.personColors(th, p.PersonID)
	border := th.TileBorder
	if a.pulsing(p.PersonID) && p.Settings.NowAuto {
		border = th.AccentFill
	}
	c.Outline(r, ui.Radius, 4, border, bg)
	c.TextIn(image.Rect(r.Min.X+14, r.Min.Y+8, r.Max.X-14, r.Min.Y+36), ui.Bold, 18, ui.Left, p.Name, fg)
	body := image.Rect(r.Min.X+14, r.Min.Y+36, r.Max.X-14, r.Max.Y-22)
	switch {
	case p.Now != nil:
		c.Icon(p.Now.Icon, image.Pt(body.Min.X+20, body.Min.Y+body.Dy()/2), 36, fg)
		c.TextIn(image.Rect(body.Min.X+48, body.Min.Y, body.Max.X, body.Max.Y), ui.Bold, 24, ui.Left, p.Now.Title, fg)
		a.drawTimeBar(c, image.Rect(r.Min.X+14, r.Max.Y-18, r.Max.X-14, r.Max.Y-10), p.Now, fg)
	case len(p.Choices) > 0:
		c.TextIn(body, ui.Bold, 22, ui.Left, msgPick, fg)
	default:
		helper := ""
		if p.Coming[0].Helper != nil {
			helper = *p.Coming[0].Helper
		}
		c.TextIn(body, ui.Bold, 22, ui.Left, fmt.Sprintf(msgComingFm, helper), fg)
		return // nothing to open
	}
	c.OnTap("now-card:"+strconv.Itoa(p.PersonID), r, func() { a.guid.open = p.PersonID })
}

// drawTimeBar shows how much of the time to the deadline has gone, when the moment has one.
func (a *App) drawTimeBar(c *ui.Canvas, r image.Rectangle, o *api.Occurrence, col color.RGBA) {
	due, ok1 := parseServerTime(o.DueAt)
	end, ok2 := parseServerTime(o.Deadline)
	if !ok1 || !ok2 || !end.After(due) {
		return
	}
	f := float64(a.now().Sub(due)) / float64(end.Sub(due))
	f = min(max(f, 0), 1)
	track := col
	track.A = 0x40
	c.RoundRect(r, r.Dy()/2, track)
	c.RoundRect(image.Rect(r.Min.X, r.Min.Y, r.Min.X+int(float64(r.Dx())*f), r.Max.Y), r.Dy()/2, col)
}

// drawGuidance is the full 'now' screen over the dashboard, when there is one.
func (a *App) drawGuidance(c *ui.Canvas, th ui.Theme) {
	p, ok := a.fullPerson()
	if !ok {
		return
	}
	c.ClearHits()
	b := c.Bounds()
	c.Fill(b, th.Background)
	card := b.Inset(edge)
	bg, _ := a.personColors(th, p.PersonID)
	border := bg
	if a.pulsing(p.PersonID) {
		border = th.AccentFill
	}
	c.Outline(card, 24, 6, border, th.Panel)
	c.TextIn(image.Rect(card.Min.X+32, card.Min.Y+16, card.Max.X-120, card.Min.Y+64), ui.Bold, 26, ui.Left, p.Name, th.Text)
	if a.guid.open == p.PersonID && (a.guid.praise == nil || a.guid.praise.person != p.PersonID) {
		closeR := image.Rect(card.Max.X-16-64, card.Min.Y+12, card.Max.X-16, card.Min.Y+12+64)
		c.Cross(closeR, 22, 3, th.TextMuted)
		c.OnTap("now-close", closeR, func() { a.guid.open = 0 })
	}
	body := image.Rect(card.Min.X+32, card.Min.Y+72, card.Max.X-32, card.Max.Y-24)
	switch {
	case a.guid.praise != nil && a.guid.praise.person == p.PersonID:
		a.drawCompliment(c, th, body, p)
	case p.Now == nil:
		a.drawChoices(c, th, body, p)
	default:
		a.drawNow(c, th, body, p)
	}
}

func (a *App) drawCompliment(c *ui.Canvas, th ui.Theme, r image.Rectangle, p api.GuidancePerson) {
	c.Symbol("star", image.Pt(r.Min.X+r.Dx()/2, r.Min.Y+r.Dy()/2-60), 120, th.AccentFill)
	c.TextIn(image.Rect(r.Min.X, r.Min.Y+r.Dy()/2+20, r.Max.X, r.Min.Y+r.Dy()/2+80), ui.Bold, 36, ui.Center, a.guid.praise.text, th.Text)
	c.OnTap("compliment", r, func() {}) // a tap does nothing; it goes by itself
}

func (a *App) drawChoices(c *ui.Canvas, th ui.Theme, r image.Rectangle, p api.GuidancePerson) {
	c.TextIn(image.Rect(r.Min.X, r.Min.Y, r.Max.X, r.Min.Y+56), ui.Bold, 32, ui.Center, msgPick, th.Text)
	n := len(p.Choices)
	gap := 16
	w := (r.Dx() - gap*(n-1)) / n
	top := r.Min.Y + 80
	for i := range p.Choices {
		o := p.Choices[i]
		box := image.Rect(r.Min.X+i*(w+gap), top, r.Min.X+i*(w+gap)+w, r.Max.Y-16)
		c.Outline(box, 20, 2, th.ControlBorder, th.Tile)
		c.Icon(o.Icon, image.Pt(box.Min.X+box.Dx()/2, box.Min.Y+box.Dy()/2-40), 80, th.Text)
		c.TextIn(image.Rect(box.Min.X+12, box.Min.Y+box.Dy()/2+20, box.Max.X-12, box.Min.Y+box.Dy()/2+70), ui.Bold, 26, ui.Center, o.Title, th.Text)
		c.OnTap("choice:"+strconv.Itoa(o.TaskID), box, func() { a.actOn(p, &o, "pick") })
	}
}

// buttons lays out labelled buttons side by side at the foot of r.
func buttons(c *ui.Canvas, th ui.Theme, r image.Rectangle, items []guidButton) {
	if len(items) == 0 {
		return
	}
	h := 88
	if compact(c.Bounds()) {
		h = 72
	}
	gap := 16
	w := (r.Dx() - gap*(len(items)-1)) / len(items)
	y := r.Max.Y - h
	for i, it := range items {
		box := image.Rect(r.Min.X+i*(w+gap), y, r.Min.X+i*(w+gap)+w, y+h)
		c.Button(th, it.id, box, it.label, it.primary, true, it.action)
	}
}

type guidButton struct {
	id, label string
	primary   bool
	action    func()
}

func (a *App) drawNow(c *ui.Canvas, th ui.Theme, r image.Rectangle, p api.GuidancePerson) {
	o := p.Now
	g := &a.guid
	small := compact(c.Bounds())
	if p.Settings.ShowNext && p.Next != nil {
		c.TextIn(image.Rect(r.Min.X, r.Max.Y-28, r.Max.X, r.Max.Y), ui.Regular, 20, ui.Center, fmt.Sprintf(msgNextFm, p.Next.Title), th.TextMuted)
		r.Max.Y -= 36
	}
	cant := ""
	if o.Cant != nil {
		cant = *o.Cant
	}
	switch {
	case cant == "offered" || g.asked[p.PersonID]:
		a.drawMessage(c, th, r, o, msgHelpAsk)
		buttons(c, th, r, []guidButton{
			{"help-yes", msgYes, true, func() { a.act(p, "help") }},
			{"help-no", msgNo, false, func() { a.act(p, "decline") }},
		})
	case cant == "helping" && len(o.Steps) > 0 && o.CurrentStep == nil:
		a.drawMessage(c, th, r, o, "") // the steps start (afterAction)
	case cant == "waiting":
		a.drawMessage(c, th, r, o, msgToCaregiver)
		buttons(c, th, r, []guidButton{{"now-done", msgReady, true, func() { a.act(p, "done") }}})
	case cant == "helping" && len(o.Steps) == 0:
		a.drawMessage(c, th, r, o, msgHelpVoice)
		buttons(c, th, r, []guidButton{
			{"now-done", msgReady, true, func() { a.act(p, "done") }},
			{"now-cant", msgCant, false, func() { a.act(p, "decline") }},
		})
	case o.State == "started" && o.StepMode == "steps" && o.CurrentStep != nil:
		a.drawStep(c, th, r, p)
	case o.Asking:
		a.drawMessage(c, th, r, o, msgAreYou)
		buttons(c, th, r, []guidButton{
			{"ask-busy", msgBusy, false, func() { a.act(p, "busy") }},
			{"ask-done", msgReady, true, func() { a.act(p, "done") }},
			{"ask-cant", msgCant, false, func() { a.act(p, "cant") }},
		})
	case o.StepMode == "explain":
		a.drawExplanation(c, th, r, o)
		a.mainButtons(c, th, r, p, false)
	default:
		top := r.Min.Y + 20
		iconSize := 120
		if small {
			iconSize, top = 80, r.Min.Y
		}
		c.Icon(o.Icon, image.Pt(r.Min.X+r.Dx()/2, top+iconSize/2+10), iconSize, th.Text)
		ty := top + iconSize + 30
		c.TextIn(image.Rect(r.Min.X, ty, r.Max.X, ty+56), ui.Bold, 40, ui.Center, o.Title, th.Text)
		a.drawTimeBar(c, image.Rect(r.Min.X+r.Dx()/6, ty+72, r.Max.X-r.Dx()/6, ty+84), o, th.Primary)
		a.mainButtons(c, th, r, p, len(o.Steps) > 0 && o.StepMode == "steps")
	}
}

func (a *App) mainButtons(c *ui.Canvas, th ui.Theme, r image.Rectangle, p api.GuidancePerson, start bool) {
	first := guidButton{"now-done", msgReady, true, func() { a.act(p, "done") }}
	if start {
		first = guidButton{"now-start", msgStart, true, func() { a.act(p, "start") }}
	}
	items := []guidButton{first}
	if p.Now.LaterAllowed {
		items = append(items, guidButton{"now-later", msgLater, false, func() { a.act(p, "later") }})
	}
	items = append(items, guidButton{"now-cant", msgCant, false, func() { a.act(p, "cant") }})
	buttons(c, th, r, items)
}

// drawMessage is the task's title small on top and a question or message large.
func (a *App) drawMessage(c *ui.Canvas, th ui.Theme, r image.Rectangle, o *api.Occurrence, msg string) {
	c.Icon(o.Icon, image.Pt(r.Min.X+28, r.Min.Y+28), 44, th.Text)
	c.TextIn(image.Rect(r.Min.X+64, r.Min.Y, r.Max.X, r.Min.Y+56), ui.Bold, 28, ui.Left, o.Title, th.Text)
	lh := ui.LineHeight(ui.Bold, 34)
	lines := ui.Wrap(ui.Bold, 34, msg, r.Dx(), 3)
	top := r.Min.Y + 80 + (r.Dy()-80-120-len(lines)*lh)/2
	for i, l := range lines {
		c.TextIn(image.Rect(r.Min.X, top+i*lh, r.Max.X, top+(i+1)*lh), ui.Bold, 34, ui.Center, l, th.Text)
	}
}

// drawStep is one step, large (REQ-DSH-061).
func (a *App) drawStep(c *ui.Canvas, th ui.Theme, r image.Rectangle, p api.GuidancePerson) {
	o := p.Now
	i := *o.CurrentStep
	if i >= len(o.Steps) {
		return
	}
	st := o.Steps[i]
	c.TextIn(image.Rect(r.Min.X, r.Min.Y, r.Max.X, r.Min.Y+36), ui.Regular, 22, ui.Center, fmt.Sprintf(msgStepFm, i+1, len(o.Steps)), th.TextMuted)
	btnH := 88
	if compact(c.Bounds()) {
		btnH = 72
	}
	imgR := image.Rect(r.Min.X, r.Min.Y+44, r.Max.X, r.Max.Y-btnH-110)
	a.drawStepImage(c, th, imgR, st)
	ty := imgR.Max.Y + 10
	lines := ui.Wrap(ui.Bold, 34, st.Text, r.Dx(), 2)
	lh := ui.LineHeight(ui.Bold, 34)
	for j, l := range lines {
		c.TextIn(image.Rect(r.Min.X, ty+j*lh, r.Max.X, ty+(j+1)*lh), ui.Bold, 34, ui.Center, l, th.Text)
	}
	if st.TimerSeconds != nil {
		if started, ok := parseServerTime(o.StepStartedAt); ok {
			left := max(0, started.Add(time.Duration(*st.TimerSeconds)*time.Second).Sub(a.now()))
			s := int(left.Round(time.Second) / time.Second)
			label := fmt.Sprintf("%d:%02d", s/60, s%60)
			c.TextIn(image.Rect(r.Max.X-160, r.Min.Y, r.Max.X, r.Min.Y+40), ui.Bold, 30, ui.Right, label, th.AccentText)
		}
	}
	buttons(c, th, r, []guidButton{{"step-done", msgReady, true, func() { a.act(p, "step") }}})
}

func (a *App) drawStepImage(c *ui.Canvas, th ui.Theme, r image.Rectangle, st api.Step) {
	if r.Dy() < 40 {
		return
	}
	if st.PhotoURL != nil {
		if img := a.guid.photos[*st.PhotoURL]; img != nil {
			drawFitted(c, img, r)
			return
		}
	}
	icon := ui.DefaultIcon
	if st.Icon != nil && *st.Icon != "" {
		icon = *st.Icon
	} else if st.PhotoURL != nil {
		return // the photo is still on its way
	}
	c.Icon(icon, center(r), min(r.Dy(), 160), th.Text)
}

// drawFitted scales img into the middle of r, keeping its shape.
func drawFitted(c *ui.Canvas, img image.Image, r image.Rectangle) {
	sb := img.Bounds()
	if sb.Dx() == 0 || sb.Dy() == 0 {
		return
	}
	scale := min(float64(r.Dx())/float64(sb.Dx()), float64(r.Dy())/float64(sb.Dy()))
	w, h := int(float64(sb.Dx())*scale), int(float64(sb.Dy())*scale)
	dst := image.Rect(r.Min.X+(r.Dx()-w)/2, r.Min.Y+(r.Dy()-h)/2, 0, 0)
	dst.Max = dst.Min.Add(image.Pt(w, h))
	xdraw.ApproxBiLinear.Scale(c.Img, dst, img, sb, xdraw.Over, nil)
}

// drawExplanation is all steps as a list, for 'Alleen uitleg' (REQ-DSH-061); in two columns when one
// does not hold them.
func (a *App) drawExplanation(c *ui.Canvas, th ui.Theme, r image.Rectangle, o *api.Occurrence) {
	c.TextIn(image.Rect(r.Min.X, r.Min.Y, r.Max.X, r.Min.Y+48), ui.Bold, 32, ui.Center, o.Title, th.Text)
	rowH := 52
	list := image.Rect(r.Min.X, r.Min.Y+56, r.Max.X, r.Max.Y-104)
	perCol := max(1, list.Dy()/rowH)
	cols := 1
	if len(o.Steps) > perCol {
		cols = 2
	}
	colW := (list.Dx() - 24*(cols-1)) / cols
	for i, st := range o.Steps {
		if i >= perCol*cols {
			break
		}
		x, y := list.Min.X+(i/perCol)*(colW+24), list.Min.Y+(i%perCol)*rowH
		icon := ui.DefaultIcon
		if st.Icon != nil && *st.Icon != "" {
			icon = *st.Icon
		}
		if st.PhotoURL != nil && a.guid.photos[*st.PhotoURL] != nil {
			drawFitted(c, a.guid.photos[*st.PhotoURL], image.Rect(x, y+4, x+44, y+48))
		} else {
			c.Icon(icon, image.Pt(x+22, y+rowH/2), 34, th.Text)
		}
		c.TextIn(image.Rect(x+56, y, x+colW, y+rowH), ui.Regular, 24, ui.Left, strconv.Itoa(i+1)+". "+st.Text, th.Text)
	}
}
