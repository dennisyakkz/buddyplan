// Package repo keeps the dashboard data: in memory, in the cache file, and fresh from the server. It is
// dashboard_app's DataRepository, with the Room database replaced by store.Cache.
package repo

import (
	"context"
	"errors"
	"log"
	"slices"
	"sync"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/api"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/store"
)

// Outcome is how a sync went.
type Outcome int

const (
	// Success: the data changed (or a refresh was forced) and was reloaded.
	Success Outcome = iota
	// Unchanged: the server's etag is the one of the cached data.
	Unchanged
	// Failed: the server could not be reached or answered wrongly; the cache stays (REQ-DSH-005).
	Failed
	// AuthRequired: the server refused the token (REQ-DSH-012).
	AuthRequired
)

func (o Outcome) String() string {
	return [...]string{"success", "unchanged", "failed", "auth required"}[o]
}

// Result is a sync's outcome and, with Success or Unchanged, the dashboard of the viewed week.
type Result struct {
	Outcome Outcome
	Data    data.Dashboard
}

// Server is the part of api.Client the repository uses.
type Server interface {
	Etag(ctx context.Context) (string, error)
	DashboardRange(ctx context.Context, start, end string) (map[string]data.WeekCalendar, error)
	Tasks(ctx context.Context, start, end string) ([]data.CachedTask, error)
	CompleteTask(ctx context.Context, id string) (string, error)
}

// Repo is safe for use from several goroutines; one operation runs at a time.
type Repo struct {
	mu     sync.Mutex
	server Server
	store  store.Store
	now    func() time.Time // time.Now: the OS's clock and time zone
	cache  store.Cache
}

// New loads the cache from st. now is time.Now outside tests: "today" is the OS's local date.
func New(server Server, st store.Store, now func() time.Time) (*Repo, error) {
	c, err := st.LoadCache()
	if err != nil {
		// A cache that can't be read is not worth refusing to start for: the next sync refills it.
		log.Printf("repo: cache not readable, starting empty: %v", err)
		c = store.Cache{}
	}
	if c.Bundle.Weeks == nil {
		c.Bundle.Weeks = map[string]data.WeekCalendar{}
	}
	return &Repo{server: server, store: st, now: now, cache: c}, nil
}

func (r *Repo) today() string { return data.Today(r.now()) }

// Cached gives the cached dashboard of viewMonday, or of the cached week nearest to it, false when
// nothing is cached.
func (r *Repo) Cached(viewMonday string) (data.Dashboard, bool) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.cachedLocked(viewMonday)
}

func (r *Repo) cachedLocked(viewMonday string) (data.Dashboard, bool) {
	if d, ok := r.forWeek(viewMonday); ok {
		return d, true
	}
	best, bestDist := "", -1
	for w := range r.cache.Bundle.Weeks {
		if d := data.WeeksBetween(w, viewMonday); bestDist < 0 || d < bestDist || (d == bestDist && w < best) {
			best, bestDist = w, d
		}
	}
	if best == "" {
		return data.Dashboard{}, false
	}
	return r.forWeek(best)
}

// Week gives the cached dashboard of exactly the week of monday, false when it is not cached.
func (r *Repo) Week(monday string) (data.Dashboard, bool) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.forWeek(monday)
}

// Sync checks the server's etag and, when anything changed, the day changed or force is set, reloads
// every week worth keeping plus today's window (REQ-DSH-001, REQ-DSH-002). The etag is read before the
// data, so a change made during the download is picked up by the next sync.
func (r *Repo) Sync(ctx context.Context, force bool, viewMonday string) Result {
	r.mu.Lock()
	defer r.mu.Unlock()

	etag, err := r.server.Etag(ctx)
	if err != nil {
		return failure(err)
	}
	today := r.today()
	if !force && etag == r.cache.Etag && today == r.cache.LastDay {
		if d, ok := r.forWeek(viewMonday); ok {
			return Result{Outcome: Unchanged, Data: d}
		}
	}

	bundle, err := r.refresh(ctx, r.weeksToRefresh(viewMonday))
	if err != nil {
		return failure(err)
	}
	r.cache.Bundle = bundle
	r.cache.Etag = etag
	r.cache.LastDay = today
	r.cache.LastSyncMs = r.now().UnixMilli()
	r.persist()
	d, ok := r.forWeek(viewMonday)
	if !ok {
		return Result{Outcome: Failed}
	}
	return Result{Outcome: Success, Data: d}
}

// LoadWeek gives the dashboard of a week the user navigated to, from the cache or else from the
// server, and fetches the weeks beyond it when the cache runs out soon. Offline it falls back to the
// nearest cached week.
func (r *Repo) LoadWeek(ctx context.Context, monday string) (data.Dashboard, bool) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if d, ok := r.forWeek(monday); ok {
		r.prefetch(ctx, monday)
		return d, true
	}
	b, err := r.fetch(ctx, []string{monday}, r.cache.Bundle)
	if err != nil {
		return r.cachedLocked(monday)
	}
	r.cache.Bundle = b
	r.prefetch(ctx, monday)
	r.persist()
	return r.forWeek(monday)
}

// Complete reports a task as done (REQ-DSH-022). On success the cached task shows as done, or as
// waiting when it needs approval (REQ-DSH-026), until the next sync brings the server's view.
func (r *Repo) Complete(ctx context.Context, id string) data.Completion {
	r.mu.Lock()
	defer r.mu.Unlock()
	status, err := r.server.CompleteTask(ctx, id)
	switch {
	case errors.Is(err, api.ErrForbidden):
		return data.CompletionNotAllowed
	case err != nil:
		log.Printf("repo: completing task %s failed: %v", id, err)
		return data.CompletionFailed
	}
	result := data.CompletionOf(status)
	for i, t := range r.cache.Bundle.Tasks {
		if t.ID != id {
			continue
		}
		if result == data.CompletedWaiting {
			t.WaitingForApproval = true
		} else {
			t.Completed, t.WaitingForApproval = true, false
		}
		r.cache.Bundle.Tasks[i] = t
	}
	r.cache.Etag = "" // the next sync reloads
	r.persist()
	return result
}

// Snapshot is a copy of the cached data and when it last came fresh from the server (zero when
// never), for the glance file (REQ-ECH-021).
func (r *Repo) Snapshot() (data.Bundle, time.Time) {
	r.mu.Lock()
	defer r.mu.Unlock()
	b := data.Bundle{Tasks: slices.Clone(r.cache.Bundle.Tasks), Weeks: make(map[string]data.WeekCalendar, len(r.cache.Bundle.Weeks))}
	for k, w := range r.cache.Bundle.Weeks {
		b.Weeks[k] = w
	}
	var synced time.Time
	if r.cache.LastSyncMs > 0 {
		synced = time.UnixMilli(r.cache.LastSyncMs)
	}
	return b, synced
}

// Reset forgets all data, after a logout or a change of server.
func (r *Repo) Reset() error {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.cache = store.Cache{Bundle: data.Bundle{Weeks: map[string]data.WeekCalendar{}}}
	return r.store.ClearCache()
}

func failure(err error) Result {
	if errors.Is(err, api.ErrAuth) {
		return Result{Outcome: AuthRequired}
	}
	log.Printf("repo: sync failed: %v", err)
	return Result{Outcome: Failed}
}

func (r *Repo) persist() {
	if err := r.store.SaveCache(r.cache); err != nil {
		log.Printf("repo: saving the cache failed: %v", err)
	}
}

// forWeek combines a cached week with today's tasks.
func (r *Repo) forWeek(monday string) (data.Dashboard, bool) {
	w, ok := r.cache.Bundle.Weeks[monday]
	if !ok {
		return data.Dashboard{}, false
	}
	today := r.today()
	var todo []data.TodoItem
	for _, t := range r.cache.Bundle.Tasks {
		if t.Date == today {
			todo = append(todo, t.TodoItem())
		}
	}
	return data.Dashboard{Todo: todo, WeekDays: w.WeekDays, Calendar: w.Calendar}, true
}

func (r *Repo) weeksToRefresh(viewMonday string) []string {
	todayMonday := data.MondayOf(r.today())
	weeks := data.DefaultWindow(todayMonday)
	for w := range r.cache.Bundle.Weeks {
		if data.ShouldKeepWeek(w, todayMonday, viewMonday) {
			weeks = append(weeks, w)
		}
	}
	return append(weeks, viewMonday)
}

// refresh reloads weeks and drops weeks and tasks outside them, so the cache can't keep growing. It
// fails as a whole: a half refresh would look up to date (REQ-DSH-005).
func (r *Repo) refresh(ctx context.Context, weeks []string) (data.Bundle, error) {
	start, end := data.DateRange(weeks)
	pruned := data.Bundle{Weeks: map[string]data.WeekCalendar{}}
	for _, t := range r.cache.Bundle.Tasks {
		if t.Date >= start && t.Date <= end {
			pruned.Tasks = append(pruned.Tasks, t)
		}
	}
	for w, c := range r.cache.Bundle.Weeks {
		if slices.Contains(weeks, w) {
			pruned.Weeks[w] = c
		}
	}
	return r.fetch(ctx, weeks, pruned)
}

// fetch loads weeks and their tasks in requests of at most 12 weeks (REQ-DSH-004) and merges them
// into a copy of base.
func (r *Repo) fetch(ctx context.Context, weeks []string, base data.Bundle) (data.Bundle, error) {
	out := data.Bundle{Tasks: slices.Clone(base.Tasks), Weeks: map[string]data.WeekCalendar{}}
	for w, c := range base.Weeks {
		out.Weeks[w] = c
	}
	for _, chunk := range data.ChunkWeekStarts(weeks, data.MaxRequestWeeks) {
		start, end := data.DateRange(chunk)
		got, err := r.server.DashboardRange(ctx, start, end)
		if err != nil {
			return base, err
		}
		for w, c := range got {
			out.Weeks[w] = c
		}
		tasks, err := r.server.Tasks(ctx, start, end)
		if err != nil {
			return base, err
		}
		kept := out.Tasks[:0:0]
		for _, t := range out.Tasks {
			if t.Date < start || t.Date > end {
				kept = append(kept, t)
			}
		}
		out.Tasks = append(kept, tasks...)
	}
	return out, nil
}

// prefetch fetches three more weeks when the viewed week is within two weeks of either end of the
// cache. A failure only means they are fetched later.
func (r *Repo) prefetch(ctx context.Context, current string) {
	if len(r.cache.Bundle.Weeks) == 0 {
		return
	}
	var cached []string
	for w := range r.cache.Bundle.Weeks {
		cached = append(cached, w)
	}
	slices.Sort(cached)
	first, last := cached[0], cached[len(cached)-1]
	var want []string
	if data.WeeksBetween(current, last) <= data.PrefetchThreshold {
		for i := 1; i <= data.PrefetchChunkWeeks; i++ {
			want = append(want, data.AddWeeks(last, i))
		}
	}
	if data.WeeksBetween(first, current) <= data.PrefetchThreshold {
		for i := data.PrefetchChunkWeeks; i >= 1; i-- {
			want = append(want, data.AddWeeks(first, -i))
		}
	}
	var missing []string
	for _, w := range want {
		if _, ok := r.cache.Bundle.Weeks[w]; !ok {
			missing = append(missing, w)
		}
	}
	if len(missing) == 0 {
		return
	}
	if b, err := r.fetch(ctx, missing, r.cache.Bundle); err == nil {
		r.cache.Bundle = b
		r.persist()
	}
}
