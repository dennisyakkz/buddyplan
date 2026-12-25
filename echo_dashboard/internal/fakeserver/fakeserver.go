// Package fakeserver is a stand-in for the Buddyplan backend's dashboard endpoints, for tests.
package fakeserver

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
)

// Server answers like the backend from its fields; set them before or between requests.
type Server struct {
	*httptest.Server

	mu       sync.Mutex
	Token    string
	Etag     string
	Persons  []string            // one calendar row per name in every week
	Tasks    []data.CachedTask   // filtered by date range
	Status   map[string]int      // path → status code to answer instead
	Complete map[string]string   // task ID → status ("done" or "waiting")
	Requests []string            // paths, in order
	Logins   []map[string]string // bodies of POST /api/auth/login
	Users    []map[string]any    // GET /api/app/users; nil gives one person
	Queries  []map[string]string // query of each request

	// The Echo Show update API (REQ-BE-053): no release while Echo.Version is "".
	Echo        EchoRelease
	EchoProgram []byte
	EchoSig     string

	// The voice token API (REQ-BE-123): 503 while Voice is false. VoiceTokens counts the tokens given.
	Voice       bool
	VoiceTokens int
	VoiceLife   time.Duration // one hour when 0
	Now         func() time.Time

	// The device access API (REQ-BE-162).
	SSH      bool
	SSHKeys  []string
	Revision string // "r1" when ""

	// Task guidance (REQ-BE-187, REQ-BE-188).
	Guidance      map[string]any            // GET /api/guidance; no persons when nil
	Actions       []string                  // "<task>/<action>" of each POST /api/guidance/...
	ActionAnswers map[string]map[string]any // "<task>/<action>" -> answer; {"status": "ok"} when missing
	Announcements []map[string]any          // given once, on the next GET /api/app/announcements
	Results       []map[string]any          // bodies of POST /api/app/announcements/<id>/result
	Speech        []byte                    // every speech file
	Fetched       []string                  // speech and photo paths downloaded
	Photo         []byte                    // every step photo
}

// EchoRelease is the answer of /api/app/echo-upgrade.
type EchoRelease struct {
	Version    string `json:"version"`
	Size       int64  `json:"size"`
	SHA256     string `json:"sha256"`
	UploadedAt string `json:"uploaded_at"`
}

// New starts a server that accepts token.
func New(token string) *Server {
	s := &Server{Token: token, Etag: "e1", Persons: []string{"Kind"}, Status: map[string]int{}, Complete: map[string]string{}}
	s.Server = httptest.NewServer(http.HandlerFunc(s.serve))
	return s
}

// Set changes the server's state under its lock.
func (s *Server) Set(f func(*Server)) {
	s.mu.Lock()
	defer s.mu.Unlock()
	f(s)
}

// Count is how many requests went to path.
func (s *Server) Count(path string) int {
	s.mu.Lock()
	defer s.mu.Unlock()
	n := 0
	for _, r := range s.Requests {
		if r == path {
			n++
		}
	}
	return n
}

func (s *Server) serve(w http.ResponseWriter, r *http.Request) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.Requests = append(s.Requests, r.URL.Path)
	q := map[string]string{}
	for k, v := range r.URL.Query() {
		q[k] = v[0]
	}
	s.Queries = append(s.Queries, q)
	if code, ok := s.Status[r.URL.Path]; ok {
		w.WriteHeader(code)
		return
	}
	if r.URL.Path != "/api/auth/login" && r.Header.Get("Authorization") != "Bearer "+s.Token {
		w.WriteHeader(http.StatusUnauthorized)
		return
	}
	var out any
	switch {
	case r.URL.Path == "/api/auth/login":
		var body map[string]string
		_ = json.NewDecoder(r.Body).Decode(&body)
		body["authorization"] = r.Header.Get("Authorization")
		s.Logins = append(s.Logins, body)
		if body["username"] != "ouder" || body["password"] != "geheim" || body["device_type"] != "dashboard" {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		out = map[string]any{"token": s.Token, "person_id": 1, "name": "Ouder"}
	case r.URL.Path == "/api/dashboard/etag":
		out = map[string]string{"etag": s.Etag}
	case r.URL.Path == "/api/dashboard":
		start, end := q["start_date"], q["end_date"]
		if data.WeeksBetween(start, data.MondayOf(end)) >= data.MaxRequestWeeks {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		var weeks []map[string]any
		for m := data.MondayOf(start); m <= end; m = data.AddWeeks(m, 1) {
			var days []data.WeekDay
			for i := range 7 {
				days = append(days, data.WeekDay{Day: "dag", Date: "datum", ISO: data.AddDays(m, i)})
			}
			var cal []data.PersonCalendar
			for _, p := range s.Persons {
				cal = append(cal, data.PersonCalendar{Name: p, Monday: []data.CalendarItem{{Title: "Afspraak " + s.Etag}}})
			}
			weeks = append(weeks, map[string]any{"week_start": m, "weekDays": days, "calendar": cal})
		}
		out = map[string]any{"todo": []any{}, "weeks": weeks}
	case r.URL.Path == "/api/mobile/tasks":
		tasks := []map[string]any{}
		for _, t := range s.Tasks {
			if t.Date >= q["start"] && t.Date <= q["end"] {
				tasks = append(tasks, map[string]any{
					"id": t.ID, "title": t.Title, "description": nil, "icon": nil, "person_id": t.PersonID,
					"date": t.Date, "completed": t.Completed, "waiting_for_approval": t.WaitingForApproval,
					"needs_approval": t.NeedsApproval,
				})
			}
		}
		out = tasks
	case strings.HasPrefix(r.URL.Path, "/api/tasks/") && strings.HasSuffix(r.URL.Path, "/complete"):
		id := strings.TrimSuffix(strings.TrimPrefix(r.URL.Path, "/api/tasks/"), "/complete")
		status, ok := s.Complete[id]
		if !ok {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		out = map[string]any{"ok": true, "status": status}
	case r.URL.Path == "/api/app/echo-upgrade":
		if s.Echo.Version == "" {
			out = map[string]any{"version": nil, "size": nil, "sha256": nil, "uploaded_at": nil}
		} else {
			out = s.Echo
		}
	case r.URL.Path == "/api/app/echo-upgrade/download":
		_, _ = w.Write(s.EchoProgram)
		return
	case r.URL.Path == "/api/app/echo-upgrade/signature":
		_, _ = w.Write([]byte(s.EchoSig))
		return
	case r.URL.Path == "/api/app/voice-token" && r.Method == http.MethodPost:
		if !s.Voice {
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		s.VoiceTokens++
		life, now := s.VoiceLife, time.Now
		if life == 0 {
			life = time.Hour
		}
		if s.Now != nil {
			now = s.Now
		}
		out = map[string]string{
			"url":        "wss://planner.example/api/voice/realtime",
			"token":      fmt.Sprintf("bpv_voice-%d", s.VoiceTokens),
			"expires_at": now().Add(life).UTC().Format(time.RFC3339),
		}
	case r.URL.Path == "/api/app/device-access":
		keys, rev := []string{}, s.Revision
		if s.SSH {
			keys = append(keys, s.SSHKeys...)
		}
		if rev == "" {
			rev = "r1"
		}
		out = map[string]any{"revision": rev, "ssh": map[string]any{"enabled": s.SSH, "authorized_keys": keys}}
	case r.URL.Path == "/api/guidance":
		out = s.Guidance
		if out == nil {
			out = map[string]any{"revision": "g0", "date": "", "persons": []any{}}
		}
	case strings.HasPrefix(r.URL.Path, "/api/guidance/") && r.Method == http.MethodPost:
		key := strings.TrimPrefix(r.URL.Path, "/api/guidance/")
		s.Actions = append(s.Actions, key)
		out = s.ActionAnswers[key]
		if out == nil {
			out = map[string]any{"status": "ok"}
		}
	case r.URL.Path == "/api/app/announcements":
		out = map[string]any{"announcements": s.Announcements}
		if s.Announcements == nil {
			out = map[string]any{"announcements": []any{}}
		}
		s.Announcements = nil
	case strings.HasPrefix(r.URL.Path, "/api/app/announcements/") && strings.HasSuffix(r.URL.Path, "/result"):
		var body map[string]any
		_ = json.NewDecoder(r.Body).Decode(&body)
		body["id"] = strings.TrimSuffix(strings.TrimPrefix(r.URL.Path, "/api/app/announcements/"), "/result")
		s.Results = append(s.Results, body)
		out = map[string]any{"ok": true}
	case strings.HasSuffix(r.URL.Path, "/speech.wav"):
		s.Fetched = append(s.Fetched, r.URL.Path)
		_, _ = w.Write(s.Speech)
		return
	case strings.HasPrefix(r.URL.Path, "/api/step-photos/"):
		s.Fetched = append(s.Fetched, r.URL.Path)
		_, _ = w.Write(s.Photo)
		return
	case r.URL.Path == "/api/app/users":
		out = s.Users
		if s.Users == nil {
			out = []map[string]any{{"id": 1, "name": "Ouder", "profile_color": "groen"}}
		}
	default:
		w.WriteHeader(http.StatusNotFound)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(out)
}
