package repo

import (
	"context"
	"testing"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/api"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/fakeserver"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/store"
)

const today = "2026-11-18" // a Wednesday
const thisWeek = "2026-11-16"

type fixture struct {
	srv   *fakeserver.Server
	st    store.Store
	clock time.Time
	repo  *Repo
	ctx   context.Context
}

func setup(t *testing.T) *fixture {
	t.Helper()
	f := &fixture{srv: fakeserver.New("tok"), st: store.Store{Dir: t.TempDir()}, ctx: context.Background()}
	t.Cleanup(f.srv.Close)
	f.clock = time.Date(2026, 11, 18, 9, 0, 0, 0, time.UTC)
	f.srv.Tasks = []data.CachedTask{
		{ID: "1", Title: "Tafel dekken", Date: today},
		{ID: "2", Title: "Kamer opruimen", Date: today, NeedsApproval: true},
		{ID: "3", Title: "Morgen", Date: "2026-11-19"},
	}
	f.repo = f.open(t)
	return f
}

func (f *fixture) open(t *testing.T) *Repo {
	t.Helper()
	c := &api.Client{BaseURL: func() string { return f.srv.URL }, Token: func() string { return "tok" }, HTTP: api.NewHTTPClient()}
	r, err := New(c, f.st, func() time.Time { return f.clock })
	if err != nil {
		t.Fatal(err)
	}
	return r
}

func title(d data.Dashboard) string { return d.Calendar[0].Monday[0].Title }

// VER-ECH-101, VER-ECH-102 (REQ-DSH-001, REQ-DSH-002): an unchanged etag costs one request; a changed
// one reloads and shows the change.
func TestSyncReloadsOnlyWhenTheEtagChanges(t *testing.T) {
	f := setup(t)
	res := f.repo.Sync(f.ctx, false, thisWeek)
	if res.Outcome != Success || len(res.Data.Todo) != 2 || title(res.Data) != "Afspraak e1" {
		t.Fatalf("first sync %v %+v", res.Outcome, res.Data)
	}

	before := len(f.srv.Requests)
	res = f.repo.Sync(f.ctx, false, thisWeek)
	if res.Outcome != Unchanged || len(f.srv.Requests) != before+1 {
		t.Errorf("unchanged sync %v made %v", res.Outcome, f.srv.Requests[before:])
	}

	f.srv.Set(func(s *fakeserver.Server) { s.Etag = "e2" })
	res = f.repo.Sync(f.ctx, false, thisWeek)
	if res.Outcome != Success || title(res.Data) != "Afspraak e2" {
		t.Errorf("changed sync %v %q", res.Outcome, title(res.Data))
	}

	if res := f.repo.Sync(f.ctx, true, thisWeek); res.Outcome != Success {
		t.Errorf("forced sync %v", res.Outcome)
	}
}

// VER-ECH-106 (REQ-DSH-006): a new day reloads, also with the same etag, and today's tasks follow it.
func TestNewDayReloadsAndShowsItsTasks(t *testing.T) {
	f := setup(t)
	f.repo.Sync(f.ctx, false, thisWeek)
	f.clock = f.clock.Add(24 * time.Hour)
	res := f.repo.Sync(f.ctx, false, thisWeek)
	if res.Outcome != Success || len(res.Data.Todo) != 1 || res.Data.Todo[0].ID != "3" {
		t.Errorf("next day %v %+v", res.Outcome, res.Data.Todo)
	}
}

// VER-ECH-104 (REQ-DSH-004): every request fits the backend's 12-week limit, and weeks far from today
// and from the viewed week are dropped.
func TestRequestsFitAndTheCacheStaysBounded(t *testing.T) {
	f := setup(t)
	f.repo.Sync(f.ctx, false, thisWeek)
	far := data.AddWeeks(thisWeek, 20)
	if _, ok := f.repo.LoadWeek(f.ctx, far); !ok {
		t.Fatal("far week not loaded")
	}
	f.repo.Sync(f.ctx, true, far)
	f.repo.Sync(f.ctx, true, thisWeek)
	for w := range f.repo.cache.Bundle.Weeks {
		if !data.ShouldKeepWeek(w, thisWeek, thisWeek) {
			t.Errorf("kept week %s", w)
		}
	}
	for i, p := range f.srv.Requests {
		if p == "/api/dashboard" {
			q := f.srv.Queries[i]
			if data.WeeksBetween(q["start_date"], data.MondayOf(q["end_date"])) >= data.MaxRequestWeeks {
				t.Errorf("request %v too long", q)
			}
		}
	}
	if f.srv.Count("/api/dashboard") == 0 {
		t.Error("no dashboard requests")
	}
}

// VER-ECH-105 (REQ-DSH-005): a failed refresh, whole or half, keeps the cached data.
func TestFailureKeepsTheCache(t *testing.T) {
	f := setup(t)
	f.repo.Sync(f.ctx, false, thisWeek)
	f.srv.Set(func(s *fakeserver.Server) {
		s.Etag = "e2"
		s.Status["/api/mobile/tasks"] = 500 // calendar loads, tasks don't: no half refresh
	})
	if res := f.repo.Sync(f.ctx, false, thisWeek); res.Outcome != Failed {
		t.Errorf("got %v", res.Outcome)
	}
	d, ok := f.repo.Cached(thisWeek)
	if !ok || title(d) != "Afspraak e1" || len(d.Todo) != 2 {
		t.Errorf("cache after failure %+v", d)
	}
	f.srv.Close()
	if res := f.repo.Sync(f.ctx, false, thisWeek); res.Outcome != Failed {
		t.Errorf("unreachable server gave %v", res.Outcome)
	}
}

// VER-ECH-112 (REQ-DSH-012): a refused token is reported as such, and the cache stays.
func TestRefusedTokenAsksForLogin(t *testing.T) {
	f := setup(t)
	f.repo.Sync(f.ctx, false, thisWeek)
	f.srv.Set(func(s *fakeserver.Server) { s.Token = "nieuw" })
	if res := f.repo.Sync(f.ctx, false, thisWeek); res.Outcome != AuthRequired {
		t.Errorf("got %v", res.Outcome)
	}
	if _, ok := f.repo.Cached(thisWeek); !ok {
		t.Error("cache gone")
	}
}

// VER-ECH-130 (REQ-DSH-030): after a restart the last data is there before any request.
func TestCacheSurvivesARestart(t *testing.T) {
	f := setup(t)
	f.repo.Sync(f.ctx, false, thisWeek)
	f.srv.Close()
	again := f.open(t)
	d, ok := again.Cached(thisWeek)
	if !ok || title(d) != "Afspraak e1" || len(d.Todo) != 2 {
		t.Errorf("after restart %+v %v", d, ok)
	}
	// A week that was never loaded falls back to the nearest cached one.
	if _, ok := again.Cached(data.AddWeeks(thisWeek, 30)); !ok {
		t.Error("no fallback week")
	}
}

// VER-ECH-122 (REQ-DSH-022, REQ-DSH-026): completing shows the task done or waiting at once.
func TestCompletingATask(t *testing.T) {
	f := setup(t)
	f.repo.Sync(f.ctx, false, thisWeek)
	f.srv.Set(func(s *fakeserver.Server) { s.Complete["1"], s.Complete["2"] = "done", "waiting" })

	if c := f.repo.Complete(f.ctx, "1"); c != data.CompletedDone {
		t.Errorf("task 1: %v", c)
	}
	if c := f.repo.Complete(f.ctx, "2"); c != data.CompletedWaiting {
		t.Errorf("task 2: %v", c)
	}
	d, _ := f.repo.Cached(thisWeek)
	states := map[string]data.TodoState{}
	for _, t := range d.Todo {
		states[t.ID] = data.State(t)
	}
	if states["1"] != data.Done || states["2"] != data.Waiting {
		t.Errorf("states %v", states)
	}
	if c := f.repo.Complete(f.ctx, "3"); c != data.CompletionNotAllowed {
		t.Errorf("forbidden task: %v", c)
	}
	f.srv.Close()
	if c := f.repo.Complete(f.ctx, "1"); c != data.CompletionFailed {
		t.Errorf("offline: %v", c)
	}
}

func TestResetForgetsEverything(t *testing.T) {
	f := setup(t)
	f.repo.Sync(f.ctx, false, thisWeek)
	if err := f.repo.Reset(); err != nil {
		t.Fatal(err)
	}
	if _, ok := f.repo.Cached(thisWeek); ok {
		t.Error("data after reset")
	}
	if _, ok := f.open(t).Cached(thisWeek); ok {
		t.Error("data after reset and restart")
	}
}
