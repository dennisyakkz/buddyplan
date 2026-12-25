package app

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/announce"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/fakeserver"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/store"
)

// clock is a settable time for the app.
type clock struct {
	mu sync.Mutex
	at time.Time
}

func (c *clock) now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.at
}

func (c *clock) add(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.at = c.at.Add(d)
}

func withClock(c *clock) func(*Options) { return func(o *Options) { o.Now = c.now } }

var guideStart = time.Date(2026, 12, 25, 8, 0, 0, 0, time.Local)

func at(t time.Time) string { return t.Format("2006-01-02T15:04:05") }

// occ is a 'now' occurrence as the server sends it.
func occ(task int, title string, extra ...map[string]any) map[string]any {
	o := map[string]any{
		"task_id": task, "date": "2026-12-25", "title": title, "icon": "md:dentistry", "state": "due",
		"step_mode": nil, "steps": []any{}, "current_step": nil, "step_started_at": nil,
		"due_at": "2026-12-25T07:50:00", "deadline": "2026-12-25T08:30:00", "later_allowed": true,
		"later_minutes": 10, "asking": false, "cant": nil, "helper": nil,
	}
	for _, e := range extra {
		for k, v := range e {
			o[k] = v
		}
	}
	return o
}

func steps(n int, timer ...int) []any {
	var out []any
	for i := range n {
		s := map[string]any{"id": 100 + i, "text": fmt.Sprintf("Stap tekst %d", i+1), "icon": "md:shower", "photo_url": nil, "timer_seconds": nil}
		if i < len(timer) && timer[i] > 0 {
			s["timer_seconds"] = timer[i]
		}
		out = append(out, s)
	}
	return out
}

// guidePerson is one person of a guidance answer.
func guidePerson(id int, name string, now map[string]any, settings map[string]any, signal int) map[string]any {
	st := map[string]any{"now_display": "card", "now_auto": true, "chooser": "system", "show_next": false, "tone": "rustig"}
	for k, v := range settings {
		st[k] = v
	}
	p := map[string]any{"person_id": id, "name": name, "now": nil, "next": nil, "choices": []any{}, "coming": []any{}, "settings": st, "signal": signal}
	if now != nil {
		p["now"] = now
	}
	return p
}

var revisions int

// guide gives the app this answer and waits until it shows it.
func guide(t *testing.T, r *running, srv *fakeserver.Server, persons ...map[string]any) {
	t.Helper()
	revisions++
	rev := fmt.Sprintf("g%d", revisions)
	srv.Set(func(s *fakeserver.Server) {
		s.Guidance = map[string]any{"revision": rev, "date": "2026-12-25", "persons": persons}
	})
	r.onLoop(r.app.refreshGuidance)
	r.eventually(t, "guidance "+rev, func() bool {
		if r.app.guid.busy {
			return false
		}
		if r.app.guid.view.Revision != rev {
			r.app.refreshGuidance()
			return false
		}
		return true
	})
}

func guided(t *testing.T, opts ...func(*Options)) (*fakeserver.Server, *running, *clock) {
	t.Helper()
	srv := fakeserver.New("tok")
	t.Cleanup(srv.Close)
	c := &clock{at: guideStart}
	r, _ := loggedInTo(t, srv, store.Settings{}, append([]func(*Options){withClock(c)}, opts...)...)
	return srv, r, c
}

func (r *running) tapOn(t *testing.T, id string) {
	t.Helper()
	p := r.hit(t, id)
	r.onLoop(func() {
		if h, ok := r.app.canvas.HitAt(p); ok && h.Action != nil {
			h.Action()
		}
	})
}

func actions(srv *fakeserver.Server) []string {
	var out []string
	srv.Set(func(s *fakeserver.Server) { out = append([]string(nil), s.Actions...) })
	return out
}

func waitAction(t *testing.T, r *running, srv *fakeserver.Server, want string) {
	t.Helper()
	r.eventually(t, "action "+want, func() bool {
		for _, a := range actions(srv) {
			if a == want {
				return !r.app.guid.acting
			}
		}
		return false
	})
}

func (r *running) full() (int, bool) {
	var id int
	var ok bool
	r.onLoop(func() {
		p, k := r.app.fullPerson()
		id, ok = p.PersonID, k
	})
	return id, ok
}

func (r *running) texts() string {
	var s string
	r.onLoop(func() { s = strings.Join(r.app.Frame(1280, 800).Texts, "|") })
	return s
}

func (r *running) shows(t *testing.T, want ...string) {
	t.Helper()
	got := r.texts()
	for _, w := range want {
		if !strings.Contains(got, w) {
			t.Errorf("screen lacks %q; it shows %s", w, got)
		}
	}
}

func (r *running) lacks(t *testing.T, notWant ...string) {
	t.Helper()
	got := r.texts()
	for _, w := range notWant {
		if strings.Contains(got, w) {
			t.Errorf("screen shows %q; it shows %s", w, got)
		}
	}
}

// VER-ECH-160 (REQ-DSH-060): 'card on top' puts a card with the person's name and task on top of the
// tasks; tapping it opens the full 'now' screen.
func TestNowCard(t *testing.T) {
	srv, r, _ := guided(t)
	guide(t, r, srv, guidePerson(4, "Sam", occ(7, "Tanden poetsen"), nil, 1))
	if !r.has("now-card:4") {
		t.Fatal("no card")
	}
	r.shows(t, "Sam", "Tanden poetsen")
	if _, ok := r.full(); ok {
		t.Fatal("full screen with 'card on top'")
	}
	r.tapOn(t, "now-card:4")
	if id, ok := r.full(); !ok || id != 4 {
		t.Fatalf("full screen of %d %v after tapping the card", id, ok)
	}
	r.tapOn(t, "now-close")
	if _, ok := r.full(); ok {
		t.Error("full screen stays after closing it")
	}
}

// VER-ECH-160 (REQ-DSH-060): 'full screen, automatically' takes over the dashboard while it is 'now' and
// gives it back when it is gone.
func TestNowFullScreen(t *testing.T) {
	srv, r, _ := guided(t)
	full := map[string]any{"now_display": "full", "now_auto": true}
	guide(t, r, srv, guidePerson(4, "Sam", occ(7, "Tanden poetsen"), full, 1))
	if id, ok := r.full(); !ok || id != 4 {
		t.Fatal("no full screen")
	}
	if r.has("settings") {
		t.Error("the dashboard's controls are still reachable")
	}
	guide(t, r, srv, guidePerson(4, "Sam", nil, full, 1))
	if _, ok := r.full(); ok {
		t.Error("full screen stays without a 'now'")
	}
}

// VER-ECH-160 (REQ-DSH-060): 'on request' shows only the card, and the full screen when tapped.
func TestNowOnRequest(t *testing.T) {
	srv, r, _ := guided(t)
	guide(t, r, srv, guidePerson(4, "Sam", occ(7, "Tanden poetsen"), map[string]any{"now_display": "full", "now_auto": false}, 1))
	if _, ok := r.full(); ok {
		t.Fatal("full screen 'on request' without a tap")
	}
	r.tapOn(t, "now-card:4")
	if _, ok := r.full(); !ok {
		t.Error("no full screen after the tap")
	}
}

// VER-ECH-160 (REQ-DSH-060): 'Klaar', 'Later' only while allowed and 'Lukt niet'; 'Start' in place of
// 'Klaar' for a task with steps.
func TestNowButtons(t *testing.T) {
	srv, r, _ := guided(t)
	full := map[string]any{"now_display": "full"}
	guide(t, r, srv, guidePerson(4, "Sam", occ(7, "Tanden poetsen"), full, 1))
	for id, want := range map[string]bool{"now-done": true, "now-later": true, "now-cant": true, "now-start": false} {
		if r.has(id) != want {
			t.Errorf("%s: %v, want %v", id, !want, want)
		}
	}
	r.shows(t, "Klaar", "Later", "Lukt niet")
	guide(t, r, srv, guidePerson(4, "Sam", occ(7, "Tanden poetsen", map[string]any{"later_allowed": false, "step_mode": "steps", "steps": steps(3)}), full, 1))
	for id, want := range map[string]bool{"now-done": false, "now-later": false, "now-cant": true, "now-start": true} {
		if r.has(id) != want {
			t.Errorf("with steps, no later: %s: %v, want %v", id, !want, want)
		}
	}
	r.tapOn(t, "now-cant")
	waitAction(t, r, srv, "7/cant")
}

// VER-ECH-160 (REQ-DSH-060): 'Daarna: <taak>' small below with 'Show next', not without.
func TestNowNext(t *testing.T) {
	srv, r, _ := guided(t)
	p := guidePerson(4, "Sam", occ(7, "Tanden poetsen"), map[string]any{"now_display": "full", "show_next": true}, 1)
	p["next"] = occ(8, "Aankleden")
	guide(t, r, srv, p)
	r.shows(t, "Daarna: Aankleden")
	p = guidePerson(4, "Sam", occ(7, "Tanden poetsen"), map[string]any{"now_display": "full"}, 1)
	p["next"] = occ(8, "Aankleden")
	guide(t, r, srv, p)
	r.lacks(t, "Daarna:")
}

// VER-ECH-160 (REQ-DSH-060): several persons with a full screen one after another, the one that became
// 'now' first first.
func TestNowSeveralPersons(t *testing.T) {
	srv, r, c := guided(t)
	full := map[string]any{"now_display": "full"}
	guide(t, r, srv, guidePerson(5, "Noor", nil, full, 0), guidePerson(4, "Sam", occ(7, "Tanden poetsen"), full, 1))
	c.add(time.Minute)
	guide(t, r, srv, guidePerson(5, "Noor", occ(9, "Ontbijten"), full, 1), guidePerson(4, "Sam", occ(7, "Tanden poetsen"), full, 1))
	if id, _ := r.full(); id != 4 {
		t.Fatalf("full screen of %d, want Sam's (4), who was first", id)
	}
	srv.Set(func(s *fakeserver.Server) { s.ActionAnswers = map[string]map[string]any{"7/done": {"status": "done"}} })
	r.tapOn(t, "now-done")
	waitAction(t, r, srv, "7/done")
	guide(t, r, srv, guidePerson(5, "Noor", occ(9, "Ontbijten"), full, 1), guidePerson(4, "Sam", nil, full, 1))
	c.add(3 * time.Second)
	r.onLoop(r.app.guidanceTick)
	if id, _ := r.full(); id != 5 {
		t.Errorf("full screen of %d, want Noor's (5) next", id)
	}
}

// VER-ECH-160 (REQ-DSH-060): 'Bewoner kiest' shows up to three tasks to pick from.
func TestNowResidentPicks(t *testing.T) {
	srv, r, _ := guided(t)
	p := guidePerson(4, "Sam", nil, map[string]any{"now_display": "full", "chooser": "resident"}, 0)
	p["choices"] = []any{occ(7, "Tanden poetsen"), occ(8, "Aankleden"), occ(9, "Ontbijten")}
	guide(t, r, srv, p)
	r.shows(t, "Wat ga je nu doen?", "Tanden poetsen", "Aankleden", "Ontbijten")
	r.tapOn(t, "choice:8")
	waitAction(t, r, srv, "8/pick")
}

// VER-ECH-160 (REQ-DSH-060): a new signal (a new 'now' or a reminder) pulses the card for a few seconds.
func TestNowSignal(t *testing.T) {
	srv, r, c := guided(t)
	guide(t, r, srv, guidePerson(4, "Sam", occ(7, "Tanden poetsen"), nil, 1))
	pulsing := func() (b bool) { r.onLoop(func() { b = r.app.pulsing(4) }); return }
	if pulsing() {
		t.Fatal("pulses at the first answer after start")
	}
	guide(t, r, srv, guidePerson(4, "Sam", occ(7, "Tanden poetsen"), nil, 2))
	if !pulsing() {
		t.Fatal("no pulse at a reminder")
	}
	c.add(PulseTime)
	r.onLoop(r.app.guidanceTick)
	if pulsing() {
		t.Error("still pulsing after the pulse time")
	}
}

func stepOcc(n, current int, extra ...map[string]any) map[string]any {
	o := occ(7, "Douchen", map[string]any{
		"state": "started", "step_mode": "steps", "steps": steps(n), "current_step": current,
		"step_started_at": at(guideStart),
	})
	for _, e := range extra {
		for k, v := range e {
			o[k] = v
		}
	}
	return o
}

var fullNow = map[string]any{"now_display": "full"}

// VER-ECH-161 (REQ-DSH-061): after 'Start' one step at a time with its text and 'Stap n van m';
// 'Klaar' goes to the next.
func TestStepsOneAtATime(t *testing.T) {
	srv, r, _ := guided(t)
	guide(t, r, srv, guidePerson(4, "Sam", occ(7, "Douchen", map[string]any{"step_mode": "steps", "steps": steps(3)}), fullNow, 1))
	r.tapOn(t, "now-start")
	waitAction(t, r, srv, "7/start")
	guide(t, r, srv, guidePerson(4, "Sam", stepOcc(3, 0), fullNow, 1))
	r.shows(t, "Stap 1 van 3", "Stap tekst 1")
	r.lacks(t, "Stap tekst 2")
	r.tapOn(t, "step-done")
	r.shows(t, "Stap 2 van 3", "Stap tekst 2") // at once, before the server's answer
	waitAction(t, r, srv, "7/step")
}

// VER-ECH-161, VER-ECH-163 (REQ-DSH-061, REQ-DSH-063): 'Klaar' on the last step completes the task.
func TestStepsDoneOnLast(t *testing.T) {
	srv, r, _ := guided(t)
	srv.Set(func(s *fakeserver.Server) { s.ActionAnswers = map[string]map[string]any{"7/step": {"status": "done"}} })
	guide(t, r, srv, guidePerson(4, "Sam", stepOcc(3, 2), fullNow, 1))
	r.shows(t, "Stap 3 van 3")
	r.tapOn(t, "step-done")
	waitAction(t, r, srv, "7/step")
	r.shows(t, "Goed gedaan, Sam!")
}

// VER-ECH-161 (REQ-DSH-061): a timer step counts down and goes on by itself when it is up.
func TestStepsTimer(t *testing.T) {
	srv, r, c := guided(t)
	o := stepOcc(3, 0)
	o["steps"] = steps(3, 60)
	guide(t, r, srv, guidePerson(4, "Sam", o, fullNow, 1))
	c.add(15 * time.Second)
	r.shows(t, "0:45")
	if len(actions(srv)) != 0 {
		t.Fatal("moved on before the time was up")
	}
	c.add(45 * time.Second)
	r.onLoop(r.app.guidanceTick)
	waitAction(t, r, srv, "7/step")
	r.onLoop(r.app.guidanceTick)
	if n := len(actions(srv)); n != 1 {
		t.Errorf("%d actions, want one", n)
	}
}

// VER-ECH-161 (REQ-DSH-061): 'Alleen uitleg' shows all steps as a list with one 'Klaar'.
func TestStepsExplanationOnly(t *testing.T) {
	srv, r, _ := guided(t)
	guide(t, r, srv, guidePerson(4, "Sam", occ(7, "Douchen", map[string]any{"step_mode": "explain", "steps": steps(3)}), fullNow, 1))
	r.shows(t, "1. Stap tekst 1", "2. Stap tekst 2", "3. Stap tekst 3")
	if r.has("now-start") || !r.has("now-done") {
		t.Error("'Alleen uitleg' wants 'Klaar', not 'Start'")
	}
}

// VER-ECH-161 (REQ-DSH-061): after a pause 'Start' continues at the step where it stopped.
func TestStepsResume(t *testing.T) {
	srv, r, _ := guided(t)
	guide(t, r, srv, guidePerson(4, "Sam", stepOcc(4, 2, map[string]any{"state": "paused"}), fullNow, 1))
	r.tapOn(t, "now-start")
	waitAction(t, r, srv, "7/start")
	guide(t, r, srv, guidePerson(4, "Sam", stepOcc(4, 2), fullNow, 1))
	r.shows(t, "Stap 3 van 4", "Stap tekst 3")
}

// VER-ECH-162 (REQ-DSH-062): 'Later' says when it comes back.
func TestLaterText(t *testing.T) {
	srv, r, _ := guided(t)
	srv.Set(func(s *fakeserver.Server) {
		s.ActionAnswers = map[string]map[string]any{"7/later": {"status": "ok", "minutes": 10}}
	})
	guide(t, r, srv, guidePerson(4, "Sam", occ(7, "Tanden poetsen"), fullNow, 1))
	r.tapOn(t, "now-later")
	waitAction(t, r, srv, "7/later")
	r.eventually(t, "toast", func() bool { return r.app.dash.toast == "Over 10 minuten weer" })
}

// VER-ECH-162 (REQ-DSH-062): the chain's question as 'Lukt het?' with its three buttons.
func TestAreYouDoingIt(t *testing.T) {
	srv, r, _ := guided(t)
	guide(t, r, srv, guidePerson(4, "Sam", occ(7, "Tanden poetsen", map[string]any{"asking": true}), fullNow, 2))
	r.shows(t, "Lukt het?", "Ja, ik ben bezig", "Klaar", "Lukt niet")
	r.tapOn(t, "ask-busy")
	waitAction(t, r, srv, "7/busy")
}

// VER-ECH-162 (REQ-DSH-062): 'Lukt niet' asks 'Zal ik je helpen?'; 'Ja' goes through the steps.
func TestCantHelp(t *testing.T) {
	srv, r, _ := guided(t)
	o := occ(7, "Douchen", map[string]any{"step_mode": "steps", "steps": steps(2)})
	guide(t, r, srv, guidePerson(4, "Sam", o, fullNow, 1))
	r.tapOn(t, "now-cant")
	waitAction(t, r, srv, "7/cant")
	r.shows(t, "Zal ik je helpen?", "Ja", "Nee")
	r.tapOn(t, "help-yes")
	waitAction(t, r, srv, "7/help")
	waitAction(t, r, srv, "7/start")
	// Without steps, the help is the voice buddy's.
	guide(t, r, srv, guidePerson(4, "Sam", occ(8, "Opruimen", map[string]any{"cant": "helping"}), fullNow, 1))
	r.shows(t, "Vraag je buddy om hulp")
}

// VER-ECH-162 (REQ-DSH-062): 'Nee', or help that did not end in done, tells the caregiver.
func TestCantNoHelp(t *testing.T) {
	srv, r, _ := guided(t)
	guide(t, r, srv, guidePerson(4, "Sam", occ(7, "Tanden poetsen", map[string]any{"cant": "offered"}), fullNow, 1))
	r.tapOn(t, "help-no")
	waitAction(t, r, srv, "7/decline")
	r.eventually(t, "toast", func() bool { return r.app.dash.toast == "Je begeleider krijgt een bericht" })
	guide(t, r, srv, guidePerson(4, "Sam", occ(7, "Tanden poetsen", map[string]any{"cant": "waiting"}), fullNow, 1))
	r.shows(t, "Je begeleider krijgt een bericht")
}

// VER-ECH-162 (REQ-DSH-062): while a caregiver comes, the card says so.
func TestComingToHelp(t *testing.T) {
	srv, r, _ := guided(t)
	p := guidePerson(4, "Sam", nil, nil, 1)
	p["coming"] = []any{occ(7, "Tanden poetsen", map[string]any{"cant": "coming", "helper": "Ouder"})}
	guide(t, r, srv, p)
	r.shows(t, "Ouder komt helpen")
}

// VER-ECH-163 (REQ-DSH-063): the compliment in the profile's tone.
func TestComplimentTone(t *testing.T) {
	for tone, want := range map[string]string{"rustig": "Goed gedaan, Sam!", "direct": "Top, klaar!", "speels": "Joepie, Sam! Weer een ster erbij!"} {
		t.Run(tone, func(t *testing.T) {
			srv, r, _ := guided(t)
			srv.Set(func(s *fakeserver.Server) { s.ActionAnswers = map[string]map[string]any{"7/done": {"status": "done"}} })
			guide(t, r, srv, guidePerson(4, "Sam", occ(7, "Tanden poetsen"), map[string]any{"now_display": "full", "tone": tone}, 1))
			r.tapOn(t, "now-done")
			waitAction(t, r, srv, "7/done")
			r.shows(t, want)
		})
	}
}

// VER-ECH-163 (REQ-DSH-063): after about two seconds the next 'now', or the dashboard.
func TestComplimentThenNext(t *testing.T) {
	srv, r, c := guided(t)
	srv.Set(func(s *fakeserver.Server) {
		s.ActionAnswers = map[string]map[string]any{"7/done": {"status": "waiting"}}
	})
	guide(t, r, srv, guidePerson(4, "Sam", occ(7, "Tanden poetsen"), nil, 1))
	r.tapOn(t, "now-card:4")
	r.tapOn(t, "now-done")
	waitAction(t, r, srv, "7/done")
	guide(t, r, srv, guidePerson(4, "Sam", occ(8, "Aankleden"), nil, 2))
	r.shows(t, "Goed gedaan, Sam!")
	r.lacks(t, "Aankleden")
	c.add(ComplimentTime)
	r.onLoop(r.app.guidanceTick)
	if _, ok := r.full(); ok {
		t.Error("full screen after the compliment with 'card on top'")
	}
	r.shows(t, "Aankleden")
}

// VER-ECH-070 (REQ-ECH-070): from protocol 7 the server's announcements are written with their speech,
// their results reported back, and a step is read out quietly as it is shown; logging out clears them.
func TestAnnouncementsPlayed(t *testing.T) {
	var share string
	opt := func(o *Options) {
		withShare(&share)(o)
		o.Env.Protocol = 7
	}
	srv, r, _ := guided(t, opt)
	srv.Set(func(s *fakeserver.Server) {
		s.Speech = []byte("RIFF-wav")
		s.Announcements = []map[string]any{{
			"id": 31, "person_id": 4, "kind": "now", "sound": "reminder", "text": "Sam, het is tijd.",
			"priority": "alarm", "expires_at": "2026-12-25T08:05:00+01:00",
			"speech_url": "/api/app/announcements/31/speech.wav",
		}}
	})
	guide(t, r, srv, guidePerson(4, "Sam", occ(7, "Tanden poetsen"), nil, 1))
	r.onLoop(r.app.refreshAnnouncements)
	dir := filepath.Join(share, announce.SubDir)
	var a announce.Announcement
	r.eventually(t, "announcement file", func() bool {
		b, err := os.ReadFile(filepath.Join(dir, "bp-31.json"))
		return err == nil && strings.Contains(string(b), `"priority":"alarm"`) && strings.Contains(string(b), `"page":true`)
	})
	if b, _ := os.ReadFile(filepath.Join(dir, "speech-bp-31.wav")); string(b) != "RIFF-wav" {
		t.Errorf("speech %q", b)
	}
	_ = a
	var q map[string]string
	srv.Set(func(s *fakeserver.Server) {
		for i, p := range s.Requests {
			if p == "/api/app/announcements" {
				q = s.Queries[i]
			}
		}
	})
	if q["person_ids"] != "4" || q["device_id"] != "d" {
		t.Errorf("asked with %v", q)
	}

	// The device played it.
	res := `{"format":1,"id":"bp-31","status":"played","page":true,"at":"2026-12-25T08:00:05+01:00"}`
	if err := os.WriteFile(filepath.Join(dir, "bp-31.result.json"), []byte(res), 0o644); err != nil {
		t.Fatal(err)
	}
	r.eventually(t, "result reported", func() bool {
		if r.app.annc.busy {
			return false
		}
		var n int
		srv.Set(func(s *fakeserver.Server) { n = len(s.Results) })
		if n == 0 {
			r.app.refreshAnnouncements()
		}
		return n > 0
	})
	srv.Set(func(s *fakeserver.Server) {
		if got := s.Results[0]; got["id"] != "31" || got["status"] != "played" || got["device_id"] != "d" {
			t.Errorf("result %v", got)
		}
	})

	// A step is read out as it is shown, quietly.
	guide(t, r, srv, guidePerson(4, "Sam", stepOcc(2, 0), fullNow, 1))
	r.onLoop(r.app.guidanceTick)
	r.eventually(t, "step speech", func() bool {
		m, _ := filepath.Glob(filepath.Join(dir, "app-step-100-*.json"))
		if len(m) == 0 {
			return false
		}
		b, _ := os.ReadFile(m[0])
		return strings.Contains(string(b), `"priority":"low"`)
	})

	r.onLoop(r.app.sessionExpired)
	r.eventually(t, "cleared", func() bool {
		m, _ := filepath.Glob(filepath.Join(dir, "*.json"))
		return len(m) == 0
	})
}

// Without protocol 7 nothing is fetched or written.
func TestAnnouncementsNeedProtocol7(t *testing.T) {
	var share string
	srv, r, _ := guided(t, protocol5(&share))
	guide(t, r, srv, guidePerson(4, "Sam", occ(7, "Tanden poetsen"), nil, 1))
	r.onLoop(r.app.refreshAnnouncements)
	time.Sleep(50 * time.Millisecond)
	if n := srv.Count("/api/app/announcements"); n != 0 {
		t.Errorf("%d announcement requests under protocol 5", n)
	}
}
