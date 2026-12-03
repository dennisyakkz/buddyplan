// Package syncer keeps the dashboard data current, as dashboard_app's DashboardSyncManager: an etag
// check every minute (REQ-DSH-001), a full reload every tenth check as a safety net, and a growing wait
// between retries while the server can't be reached. It runs whether or not the device shows the page
// (REQ-ECH-005).
package syncer

import (
	"context"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/repo"
)

// State is what the connection indicator shows (REQ-DSH-005).
type State int

const (
	Connected State = iota
	Offline
	Syncing
)

const (
	// Interval is the wait between checks while the server answers.
	Interval = time.Minute
	// ForceEvery is how many checks go by between full reloads.
	ForceEvery = 10
)

// RetryDelays are the waits after successive failures; after the last one it is Interval again.
var RetryDelays = []time.Duration{
	10 * time.Second, 20 * time.Second, 40 * time.Second, 80 * time.Second, 160 * time.Second, 300 * time.Second,
}

// Policy decides when the next sync runs and whether it is a full reload.
type Policy struct {
	retry int
	polls int
}

// NextIsForced counts a sync and says whether it is a full reload.
func (p *Policy) NextIsForced() bool {
	p.polls++
	return p.polls%ForceEvery == 0
}

// Delay is the wait after a sync with outcome o.
func (p *Policy) Delay(o repo.Outcome) time.Duration {
	if o == repo.Success || o == repo.Unchanged {
		p.retry = 0
		return Interval
	}
	if p.retry < len(RetryDelays) {
		p.retry++
		return RetryDelays[p.retry-1]
	}
	return Interval
}

// ResetRetries makes the next failure wait the shortest time again, after a forced sync.
func (p *Policy) ResetRetries() { p.retry = 0 }

// Repo is the part of repo.Repo the syncer uses.
type Repo interface {
	Cached(viewMonday string) (data.Dashboard, bool)
	Sync(ctx context.Context, force bool, viewMonday string) repo.Result
}

// Syncer runs the syncs. The callbacks run on Run's goroutine.
type Syncer struct {
	Repo           Repo
	View           func() string // the Monday of the week on screen
	OnUpdate       func(data.Dashboard)
	OnState        func(State)
	OnAuthRequired func()
	// After waits; time.After when nil. Tests replace it.
	After func(time.Duration) <-chan time.Time

	kick   chan bool
	policy Policy
}

// New makes a Syncer; set the callbacks before Run.
func New(r Repo, view func() string) *Syncer {
	return &Syncer{Repo: r, View: view, kick: make(chan bool, 1)}
}

// Kick runs a sync now, or right after the one that is running; force makes it a full reload.
func (s *Syncer) Kick(force bool) {
	for {
		select {
		case s.kick <- force:
			return
		case old := <-s.kick:
			force = force || old
		}
	}
}

// Run syncs until ctx ends.
func (s *Syncer) Run(ctx context.Context) {
	after := s.After
	if after == nil {
		after = time.After
	}
	force := false
	for {
		delay := s.once(ctx, force || s.policy.NextIsForced())
		force = false
		select {
		case <-ctx.Done():
			return
		case <-after(delay):
		case f := <-s.kick:
			force = f
			if f {
				s.policy.ResetRetries()
			}
		}
	}
}

// once is one sync; it returns the wait until the next.
func (s *Syncer) once(ctx context.Context, force bool) time.Duration {
	view := s.View()
	if d, ok := s.Repo.Cached(view); ok {
		s.update(d)
	}
	s.state(Syncing)
	res := s.Repo.Sync(ctx, force, view)
	if ctx.Err() != nil {
		return 0
	}
	switch res.Outcome {
	case repo.Success, repo.Unchanged:
		s.update(res.Data)
		s.state(Connected)
	default:
		// Keep showing the cache, marked offline (REQ-DSH-005).
		if d, ok := s.Repo.Cached(view); ok {
			s.update(d)
		}
		s.state(Offline)
		if res.Outcome == repo.AuthRequired && s.OnAuthRequired != nil {
			s.OnAuthRequired()
		}
	}
	return s.policy.Delay(res.Outcome)
}

func (s *Syncer) update(d data.Dashboard) {
	if s.OnUpdate != nil {
		s.OnUpdate(d)
	}
}

func (s *Syncer) state(st State) {
	if s.OnState != nil {
		s.OnState(st)
	}
}
