package syncer

import (
	"context"
	"testing"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/repo"
)

// VER-ECH-101 (REQ-DSH-001): one check a minute while the server answers, growing waits while it
// doesn't, and back to a minute once it answers again.
func TestPolicyDelays(t *testing.T) {
	var p Policy
	if d := p.Delay(repo.Unchanged); d != time.Minute {
		t.Errorf("unchanged: %v", d)
	}
	var got []time.Duration
	for range 8 {
		got = append(got, p.Delay(repo.Failed))
	}
	want := append(append([]time.Duration{}, RetryDelays...), time.Minute, time.Minute)
	for i := range want {
		if got[i] != want[i] {
			t.Errorf("failure %d waits %v, want %v", i+1, got[i], want[i])
		}
	}
	if d := p.Delay(repo.Success); d != time.Minute {
		t.Errorf("success: %v", d)
	}
	if d := p.Delay(repo.AuthRequired); d != RetryDelays[0] {
		t.Errorf("first failure after success: %v", d)
	}
}

func TestEveryTenthCheckIsAFullReload(t *testing.T) {
	var p Policy
	n := 0
	for range 30 {
		if p.NextIsForced() {
			n++
		}
	}
	if n != 3 {
		t.Errorf("%d full reloads in 30 checks", n)
	}
}

type fakeRepo struct {
	outcomes []repo.Outcome
	forced   []bool
	cached   bool
}

func (f *fakeRepo) Cached(string) (data.Dashboard, bool) {
	return data.Dashboard{WeekDays: []data.WeekDay{{ISO: "cache"}}}, f.cached
}

func (f *fakeRepo) Sync(_ context.Context, force bool, _ string) repo.Result {
	f.forced = append(f.forced, force)
	o := f.outcomes[0]
	if len(f.outcomes) > 1 {
		f.outcomes = f.outcomes[1:]
	}
	return repo.Result{Outcome: o, Data: data.Dashboard{WeekDays: []data.WeekDay{{ISO: "fresh"}}}}
}

// VER-ECH-105, VER-ECH-005 (REQ-DSH-005, REQ-ECH-005): the loop runs on its own, shows the cache
// marked offline when a sync fails, and asks for a login when the token is refused.
func TestRunShowsStatesAndWaits(t *testing.T) {
	r := &fakeRepo{outcomes: []repo.Outcome{repo.Success, repo.Failed, repo.AuthRequired}, cached: true}
	s := New(r, func() string { return "2026-11-16" })
	waits := make(chan time.Duration, 10)
	tick := make(chan time.Time)
	s.After = func(d time.Duration) <-chan time.Time { waits <- d; return tick }
	var states []State
	var shown []string
	auth := 0
	s.OnState = func(st State) { states = append(states, st) }
	s.OnUpdate = func(d data.Dashboard) { shown = append(shown, d.WeekDays[0].ISO) }
	s.OnAuthRequired = func() { auth++ }

	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan struct{})
	go func() { s.Run(ctx); close(done) }()
	for i, want := range []time.Duration{time.Minute, RetryDelays[0], RetryDelays[1]} {
		if got := <-waits; got != want {
			t.Errorf("wait %d: %v, want %v", i, got, want)
		}
		if i < 2 {
			tick <- time.Time{}
		}
	}
	cancel()
	<-done

	wantStates := []State{Syncing, Connected, Syncing, Offline, Syncing, Offline}
	if len(states) != len(wantStates) {
		t.Fatalf("states %v", states)
	}
	for i := range wantStates {
		if states[i] != wantStates[i] {
			t.Errorf("states %v, want %v", states, wantStates)
			break
		}
	}
	if auth != 1 {
		t.Errorf("login asked %d times", auth)
	}
	if shown[1] != "fresh" || shown[len(shown)-1] != "cache" {
		t.Errorf("shown %v", shown)
	}
}

func TestKicksWhileBusyAreFoldedIntoOne(t *testing.T) {
	s := New(&fakeRepo{}, nil)
	s.Kick(false)
	s.Kick(true)
	s.Kick(false)
	if f := <-s.kick; !f || len(s.kick) != 0 {
		t.Errorf("pending kick %v, %d more", f, len(s.kick))
	}
}

func TestKickSyncsAtOnceAndForces(t *testing.T) {
	r := &fakeRepo{outcomes: []repo.Outcome{repo.Unchanged}}
	s := New(r, func() string { return "2026-11-16" })
	waits := make(chan time.Duration, 10)
	s.After = func(d time.Duration) <-chan time.Time { waits <- d; return nil } // never fires
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan struct{})
	go func() { s.Run(ctx); close(done) }()
	<-waits
	s.Kick(true)
	<-waits
	cancel()
	<-done
	if len(r.forced) != 2 || r.forced[0] || !r.forced[1] {
		t.Errorf("forced %v", r.forced)
	}
}
