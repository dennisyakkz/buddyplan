package app

import (
	"image"
	"image/color"
	"sync/atomic"
	"testing"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/fakeserver"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/host"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/store"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/syncer"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/ui"
)

func (d *device) swipe(from, to image.Point) {
	d.send(host.Event{T: "down", X: from.X, Y: from.Y})
	mid := from.Add(to).Div(2)
	d.send(host.Event{T: "move", X: mid.X, Y: mid.Y})
	d.send(host.Event{T: "up", X: to.X, Y: to.Y})
}

// loggedInTo starts an app logged in to srv and connected to a device, with the first data shown.
func loggedInTo(t *testing.T, srv *fakeserver.Server, st store.Settings, opts ...func(*Options)) (*running, *device) {
	t.Helper()
	return loggedInWith(t, srv, st, show8, opts...)
}

// loggedInWith is loggedInTo on a device that greets with hello.
func loggedInWith(t *testing.T, srv *fakeserver.Server, st store.Settings, hello host.Hello, opts ...func(*Options)) (*running, *device) {
	t.Helper()
	st.ServerURL, st.Token, st.LoggedInAs, st.DeviceID = srv.URL, "tok", "Ouder", "d"
	r := start(t, &st, opts...)
	d := dial(t, r.socket, hello)
	d.next()
	r.eventually(t, "first data", func() bool { return r.app.hasData && r.app.syncState == syncer.Connected })
	return r, d
}

func person(id int) *int { return &id }

func (r *running) has(id string) bool {
	var ok bool
	r.onLoop(func() { _, ok = r.app.Frame(1280, 800).Find(id) })
	return ok
}

func (r *running) todo(id string) data.TodoItem {
	var out data.TodoItem
	r.onLoop(func() {
		for _, t := range r.app.visibleTodos() {
			if t.ID == id {
				out = t
			}
		}
	})
	return out
}

// VER-ECH-121 (REQ-DSH-021): today's tasks, without those of hidden persons; a done task can't be
// tapped, an open or waiting one can.
func TestTasksPanel(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	today := data.Today(time.Now())
	srv.Tasks = []data.CachedTask{
		{ID: "1", Title: "Open", Date: today, PersonID: person(4)},
		{ID: "2", Title: "Klaar", Date: today, PersonID: person(4), Completed: true},
		{ID: "3", Title: "Wacht", Date: today, PersonID: person(4), WaitingForApproval: true},
		{ID: "4", Title: "Verborgen", Date: today, PersonID: person(5)},
		{ID: "5", Title: "Morgen", Date: data.AddDays(today, 1), PersonID: person(4)},
	}
	r, _ := loggedInTo(t, srv, store.Settings{UserEnabled: map[int]bool{4: true, 5: false}})
	r.eventually(t, "tasks", func() bool { return len(r.app.dashboard.Todo) == 4 })
	for id, want := range map[string]bool{"task:1": true, "task:2": false, "task:3": true, "task:4": false, "task:5": false} {
		if got := r.has(id); got != want {
			t.Errorf("%s on screen: %v, want %v", id, got, want)
		}
	}
	var n int
	r.onLoop(func() { n = len(r.app.visibleTodos()) })
	if n != 3 {
		t.Errorf("%d tasks shown, want 3", n)
	}
}

// VER-ECH-122, VER-ECH-126, VER-ECH-117 (REQ-DSH-022, REQ-DSH-026, REQ-ECH-017): the popup, 'Ik heb het
// gedaan', and the server's answer: done, waiting with its message, refused or failed and open again.
func TestCompletingATask(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	today := data.Today(time.Now())
	srv.Tasks = []data.CachedTask{
		{ID: "1", Title: "Gewoon", Date: today},
		{ID: "2", Title: "Met bevestiging", Date: today, NeedsApproval: true},
		{ID: "3", Title: "Niet van jou", Date: today},
		{ID: "4", Title: "Server weg", Date: today},
	}
	srv.Complete = map[string]string{"1": "done", "2": "waiting", "4": "done"}
	srv.Status["/api/tasks/4/complete"] = 500
	r, d := loggedInTo(t, srv, store.Settings{})
	r.onLoop(func() { r.app.toastTime = 200 * time.Millisecond })
	r.eventually(t, "tasks", func() bool { return len(r.app.dashboard.Todo) == 4 })

	// The popup closes with ✕ and with a tap beside it.
	d.tap(r.hit(t, "task:1"))
	d.tap(r.hit(t, "popup-close"))
	r.eventually(t, "closed with ✕", func() bool { return r.app.dash.popup == nil })
	d.tap(r.hit(t, "task:1"))
	r.hit(t, "done")
	d.tap(image.Pt(60, 60))
	r.eventually(t, "closed beside it", func() bool { return r.app.dash.popup == nil })

	for _, c := range []struct {
		id, toast     string
		done, waiting bool
	}{
		{"1", "", true, false},
		{"2", data.AfterReportMessage, false, true},
		{"3", "Je mag deze taak niet afvinken.", false, false},
		{"4", "Afvinken is niet gelukt. Probeer het later opnieuw.", false, false},
	} {
		d.tap(r.hit(t, "task:"+c.id))
		d.tap(r.hit(t, "done"))
		r.eventually(t, "answer for task "+c.id, func() bool {
			_, pending := r.app.dash.override[c.id]
			return !pending && r.app.dash.popup == nil && r.app.dash.toast == c.toast
		})
		if got := r.todo(c.id); got.Completed != c.done || got.WaitingForApproval != c.waiting {
			t.Errorf("task %s: completed %v waiting %v, want %v %v", c.id, got.Completed, got.WaitingForApproval, c.done, c.waiting)
		}
		r.eventually(t, "message gone", func() bool { return r.app.dash.toast == "" })
	}
	// A waiting task offers no button.
	d.tap(r.hit(t, "task:2"))
	r.eventually(t, "popup", func() bool { return r.app.dash.popup != nil })
	if r.has("done") {
		t.Error("a waiting task offers 'Ik heb het gedaan'")
	}
}

// VER-ECH-124, VER-ECH-011 (REQ-DSH-024, REQ-ECH-011): ◀, ▶ and swipes over the calendar change the
// week, 'Vandaag' returns to the current one.
func TestWeekNavigation(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	r, d := loggedInTo(t, srv, store.Settings{})
	var this string
	r.onLoop(func() { this = r.app.todayMonday() })
	shows := func(monday string) func() bool {
		return func() bool {
			return r.app.viewMonday() == monday && len(r.app.dashboard.WeekDays) > 0 && r.app.dashboard.WeekDays[0].ISO == monday
		}
	}
	d.tap(r.hit(t, "week-next"))
	r.eventually(t, "next week", shows(data.AddWeeks(this, 1)))
	d.tap(r.hit(t, "week-next"))
	r.eventually(t, "week after", shows(data.AddWeeks(this, 2)))
	d.tap(r.hit(t, "week-today"))
	r.eventually(t, "this week", shows(this))
	d.tap(r.hit(t, "week-prev"))
	r.eventually(t, "last week", shows(data.AddWeeks(this, -1)))
	d.swipe(image.Pt(1000, 400), image.Pt(700, 410))
	r.eventually(t, "swiped to this week", shows(this))
	d.swipe(image.Pt(700, 400), image.Pt(1000, 390))
	r.eventually(t, "swiped to last week", shows(data.AddWeeks(this, -1)))
	// A swipe over the tasks doesn't change the week.
	d.swipe(image.Pt(250, 400), image.Pt(60, 400))
	time.Sleep(100 * time.Millisecond)
	r.eventually(t, "still last week", shows(data.AddWeeks(this, -1)))
}

// VER-ECH-123 (REQ-DSH-023): a day's header opens the day of everyone, a cell that of one person; it
// closes with '← Terug', after the idle time without a touch, and when the week changes.
func TestDayView(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	srv.Persons = []string{"Kind A", "Kind B"}
	r, d := loggedInTo(t, srv, store.Settings{})

	d.tap(r.hit(t, "day:0"))
	r.eventually(t, "day of everyone", func() bool { return r.app.dash.day != nil && r.app.dash.day.person == "" })
	d.tap(r.hit(t, "day-back"))
	r.eventually(t, "back", func() bool { return r.app.dash.day == nil })

	d.tap(r.hit(t, "cell:1:0"))
	r.eventually(t, "day of Kind B", func() bool { return r.app.dash.day != nil && r.app.dash.day.person == "Kind B" })
	var events []data.DayEvent
	r.onLoop(func() { events = data.DayEvents(r.app.dashboard.Calendar, 0, "Kind B") })
	if len(events) != 1 || events[0].Person != "Kind B" {
		t.Errorf("events %+v", events)
	}

	// Touches keep it open; without them it closes.
	r.onLoop(func() { r.app.dayIdle = 300 * time.Millisecond; r.app.closeDayView() })
	d.tap(r.hit(t, "day:2"))
	r.eventually(t, "open", func() bool { return r.app.dash.day != nil })
	for range 4 {
		time.Sleep(150 * time.Millisecond)
		d.tap(image.Pt(800, 700)) // on the list, no control
	}
	var open bool
	r.onLoop(func() { open = r.app.dash.day != nil })
	if !open {
		t.Fatal("closed while being touched")
	}
	r.eventually(t, "closed when idle", func() bool { return r.app.dash.day == nil })

	r.onLoop(func() { r.app.dayIdle = time.Minute })
	d.tap(r.hit(t, "day:2"))
	r.eventually(t, "open again", func() bool { return r.app.dash.day != nil })
	r.onLoop(func() { r.app.moveWeek(1) })
	r.eventually(t, "closed on another week", func() bool { return r.app.dash.day == nil })
}

// VER-ECH-127 (REQ-DSH-027): offline shows an icon that refreshes when tapped; connected shows none.
func TestConnectionStatus(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	r, d := loggedInTo(t, srv, store.Settings{})
	if r.has("connection") {
		t.Error("an offline icon while connected")
	}
	srv.Set(func(s *fakeserver.Server) { s.Status["/api/dashboard/etag"] = 500 })
	r.onLoop(r.app.refresh)
	r.eventually(t, "offline", func() bool { return r.app.syncState == syncer.Offline })
	before := srv.Count("/api/dashboard/etag")
	d.tap(r.hit(t, "connection"))
	r.eventually(t, "refreshed", func() bool { return srv.Count("/api/dashboard/etag") > before })
}

// VER-ECH-112 (REQ-DSH-012): a refused token is forgotten, the data stays, and 'Sluiten' leads to the
// login after the PIN.
func TestSessionExpired(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	r, d := loggedInTo(t, srv, store.Settings{PinEnabled: true, Pin: "1234"})
	srv.Set(func(s *fakeserver.Server) { s.Token = "other" })
	r.onLoop(r.app.refresh)
	r.eventually(t, "expired", func() bool { return r.app.dash.expired })
	if st := r.settingsOnDisk(t); st.Token != "" || st.ServerURL != srv.URL {
		t.Errorf("settings %+v", st)
	}
	var kept bool
	r.onLoop(func() { kept = r.app.hasData })
	if !kept {
		t.Error("data gone")
	}
	d.tap(r.hit(t, "expired-close"))
	for _, k := range "1234" {
		d.tap(r.hit(t, "pin:"+string(k)))
	}
	r.eventually(t, "login", func() bool {
		return r.app.view == viewSettings && r.app.set.tab == tabConnectie && !r.app.dash.expired
	})
}

// VER-ECH-050 (REQ-DSH-044, REQ-DSH-021): a done task is drawn in the normal text colour on its done fill,
// with the thumbs-up, so 'done' is not shown by fading alone.
func TestDoneTaskReadable(t *testing.T) {
	for _, th := range []ui.Theme{ui.Light, ui.Dark} {
		img := image.NewRGBA(image.Rect(0, 0, 400, 100))
		c := ui.NewCanvas(img)
		a := &App{}
		a.drawTile(c, th, img.Rect, data.TodoItem{ID: "1", Title: "Tafel dekken", Completed: true})
		counts := map[color.RGBA]int{}
		for y := 0; y < 100; y++ {
			for x := 0; x < 400; x++ {
				counts[img.RGBAAt(x, y)]++
			}
		}
		if counts[th.TileDone] == 0 || counts[th.Text] < 20 || counts[th.Primary] < 20 {
			t.Errorf("dark=%v: fill %d, text %d, thumbs-up %d pixels", th.Dark, counts[th.TileDone], counts[th.Text], counts[th.Primary])
		}
		if len(c.Hits) != 0 {
			t.Errorf("dark=%v: a done task can be tapped", th.Dark)
		}
	}
}

// VER-ECH-007 (REQ-ECH-007): on the Echo Show 5 the agenda shows today and the next two days, moves
// three days at a time, also across a week's end, comes back to today, follows a new day, and opens a
// day's view.
func TestThreeDaysOnShow5(t *testing.T) {
	srv := fakeserver.New("tok")
	defer srv.Close()
	srv.Persons = []string{"Kind"} // the fake has an item on every Monday
	var clock atomic.Pointer[time.Time]
	now := time.Now()
	clock.Store(&now)
	r, d := loggedInWith(t, srv, store.Settings{}, show5, func(o *Options) {
		o.Now = func() time.Time { return *clock.Load() }
	})
	today := data.Today(now)
	shows := func(start string) func() bool {
		return func() bool {
			days := r.app.dashboard.WeekDays
			if r.app.viewStart() != start || len(days) != ShownDays {
				return false
			}
			for i, day := range days {
				if day.ISO != data.AddDays(start, i) {
					return false
				}
				monday := data.WeekdayIndex(day.ISO) == 0
				if items := r.app.dashboard.Calendar[0].EventsForDay(i); (len(items) > 0) != monday {
					return false // a Monday's item in its own column only
				}
			}
			return true
		}
	}
	r.eventually(t, "today first", shows(today))
	d.tap(r.hit(t, "week-next"))
	r.eventually(t, "the next three days", shows(data.AddDays(today, 3)))
	d.tap(r.hit(t, "week-next"))
	r.eventually(t, "three more, across a week's end", shows(data.AddDays(today, 6)))
	d.tap(r.hit(t, "week-today"))
	r.eventually(t, "today again", shows(today))
	d.tap(r.hit(t, "week-prev"))
	r.eventually(t, "the three days before", shows(data.AddDays(today, -3)))
	d.swipe(image.Pt(800, 300), image.Pt(500, 310))
	r.eventually(t, "swiped to today", shows(today))
	d.swipe(image.Pt(500, 300), image.Pt(800, 290))
	r.eventually(t, "swiped back", shows(data.AddDays(today, -3)))

	d.tap(r.hit(t, "day:1"))
	r.eventually(t, "the day view", func() bool { return r.app.dash.day != nil && r.app.dash.day.day.ISO == data.AddDays(today, -2) })
	d.tap(r.hit(t, "day-back"))

	// A new day while today is first: the days move along.
	d.tap(r.hit(t, "week-today"))
	r.eventually(t, "today", shows(today))
	tomorrow := now.Add(24 * time.Hour)
	clock.Store(&tomorrow)
	r.onLoop(r.app.checkDay)
	r.eventually(t, "tomorrow first", shows(data.AddDays(today, 1)))
}

// VER-ECH-120 (REQ-DSH-020): an item whose three lines don't fit in a low cell, as on the Echo Show 5,
// is shown with fewer lines instead of left out.
func TestLongItemInLowCell(t *testing.T) {
	c := ui.NewCanvas(image.NewRGBA(image.Rect(0, 0, 200, 200)))
	long := data.CalendarItem{Text: "18:30 Training bij de club met het hele team en de trainers"}
	cell := image.Rect(0, 0, 180, 52) // room for two lines, not three
	if n := drawChips(c, ui.For(false), cell, []data.CalendarItem{long}); n != 1 {
		t.Errorf("%d chips drawn, want 1", n)
	}
	if n := drawChips(c, ui.For(false), cell, []data.CalendarItem{long, long}); n != 1 {
		t.Errorf("%d chips drawn in a full cell, want 1", n)
	}
	if n := drawChips(c, ui.For(false), image.Rect(0, 0, 180, 10), []data.CalendarItem{long}); n != 0 {
		t.Errorf("%d chips drawn where no line fits", n)
	}
}
