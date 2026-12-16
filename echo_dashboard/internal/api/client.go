// Package api is the client for the endpoints of the Buddyplan backend the wall dashboard uses, the
// same ones as dashboard_app's BuddyplanApi.
package api

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"

	"github.com/dennisyakkz/buddyplan/echo_dashboard/internal/data"
)

// ErrAuth is a request the server refused because the token is missing, expired or revoked (401).
var ErrAuth = errors.New("api: niet ingelogd")

// ErrForbidden is a request the server refused for this account (403).
var ErrForbidden = errors.New("api: geen rechten")

// StatusError is any other answer outside 2xx.
type StatusError struct{ Code int }

func (e *StatusError) Error() string { return fmt.Sprintf("api: server antwoordde %d", e.Code) }

// Client talks to one server. BaseURL and Token are read on every request, so settings can change
// while it is in use.
type Client struct {
	BaseURL func() string
	Token   func() string
	HTTP    *http.Client
	// Now makes the cache-busting parameter; time.Now when nil.
	Now func() time.Time
}

// NewHTTPClient has the tablet's timeouts: 5 s to connect, 10 s to read.
func NewHTTPClient() *http.Client {
	return &http.Client{
		Timeout: 15 * time.Second,
		Transport: &http.Transport{
			Proxy:                 http.ProxyFromEnvironment,
			DialContext:           (&net.Dialer{Timeout: 5 * time.Second}).DialContext,
			TLSHandshakeTimeout:   5 * time.Second,
			ResponseHeaderTimeout: 10 * time.Second,
		},
	}
}

// Login asks for a token for this device (device type "dashboard", so the backend treats it as a wall
// dashboard).
type Login struct {
	Token    string `json:"token"`
	PersonID int    `json:"person_id"`
	Name     string `json:"name"`
}

// AppUser is a person the dashboard can show.
type AppUser struct {
	ID           int    `json:"id"`
	Name         string `json:"name"`
	ProfileColor string `json:"profile_color"`
}

type task struct {
	ID                 string  `json:"id"`
	Title              string  `json:"title"`
	Description        *string `json:"description"`
	Icon               *string `json:"icon"`
	PersonID           *int    `json:"person_id"`
	ProfileColor       *string `json:"profile_color"`
	Date               string  `json:"date"`
	Completed          bool    `json:"completed"`
	WaitingForApproval bool    `json:"waiting_for_approval"`
	NeedsApproval      bool    `json:"needs_approval"`
}

type dashboardRange struct {
	Weeks []struct {
		WeekStart string                `json:"week_start"`
		WeekDays  []data.WeekDay        `json:"weekDays"`
		Calendar  []data.PersonCalendar `json:"calendar"`
	} `json:"weeks"`
	WeekDays []data.WeekDay        `json:"weekDays"`
	Calendar []data.PersonCalendar `json:"calendar"`
}

// Login logs in with a user name and password.
func (c *Client) Login(ctx context.Context, username, password, deviceID, deviceName string) (Login, error) {
	var out Login
	err := c.do(ctx, http.MethodPost, "api/auth/login", nil, map[string]string{
		"username": username, "password": password,
		"device_id": deviceID, "device_name": deviceName, "device_type": "dashboard",
	}, &out)
	return out, err
}

// Etag is the server's current version of all dashboard data.
func (c *Client) Etag(ctx context.Context) (string, error) {
	var out struct {
		Etag string `json:"etag"`
	}
	err := c.do(ctx, http.MethodGet, "api/dashboard/etag", c.bust(nil), nil, &out)
	return out.Etag, err
}

// DashboardRange gives the calendar weeks from start to end (at most 12 weeks), keyed by Monday.
func (c *Client) DashboardRange(ctx context.Context, start, end string) (map[string]data.WeekCalendar, error) {
	var out dashboardRange
	q := url.Values{"start_date": {start}, "end_date": {end}}
	if err := c.do(ctx, http.MethodGet, "api/dashboard", c.bust(q), nil, &out); err != nil {
		return nil, err
	}
	weeks := map[string]data.WeekCalendar{}
	if len(out.Weeks) == 0 {
		// An older backend answers with one week.
		if out.WeekDays == nil || out.Calendar == nil {
			return nil, errors.New("api: dashboard zonder weken")
		}
		weeks[data.MondayOf(start)] = data.WeekCalendar{WeekDays: out.WeekDays, Calendar: out.Calendar}
		return weeks, nil
	}
	for _, w := range out.Weeks {
		weeks[w.WeekStart] = data.WeekCalendar{WeekDays: w.WeekDays, Calendar: w.Calendar}
	}
	return weeks, nil
}

// Tasks gives the task occurrences from start to end.
func (c *Client) Tasks(ctx context.Context, start, end string) ([]data.CachedTask, error) {
	var raw []task
	q := url.Values{"start": {start}, "end": {end}}
	if err := c.do(ctx, http.MethodGet, "api/mobile/tasks", c.bust(q), nil, &raw); err != nil {
		return nil, err
	}
	out := make([]data.CachedTask, 0, len(raw))
	for _, t := range raw {
		ct := data.CachedTask{
			ID: t.ID, Title: t.Title, Icon: "default", PersonID: t.PersonID, Date: t.Date,
			Completed: t.Completed, WaitingForApproval: t.WaitingForApproval, NeedsApproval: t.NeedsApproval,
		}
		if t.Description != nil {
			ct.Description = *t.Description
		}
		if t.Icon != nil {
			ct.Icon = *t.Icon
		}
		if t.ProfileColor != nil {
			ct.ProfileColor = *t.ProfileColor
		}
		out = append(out, ct)
	}
	return out, nil
}

// CompleteTask reports today's occurrence of a task as done; the status is "done" or "waiting".
func (c *Client) CompleteTask(ctx context.Context, id string) (string, error) {
	var out struct {
		Status string `json:"status"`
	}
	err := c.do(ctx, http.MethodPost, "api/tasks/"+url.PathEscape(id)+"/complete", nil, nil, &out)
	return out.Status, err
}

// AppUsers lists the people the dashboard can show.
func (c *Client) AppUsers(ctx context.Context) ([]AppUser, error) {
	var out []AppUser
	err := c.do(ctx, http.MethodGet, "api/app/users", nil, nil, &out)
	return out, err
}

func (c *Client) bust(q url.Values) url.Values {
	if q == nil {
		q = url.Values{}
	}
	now := time.Now
	if c.Now != nil {
		now = c.Now
	}
	q.Set("_", strconv.FormatInt(now().UnixMilli(), 10))
	return q
}

// VoiceLogin is a voice token for this device (REQ-BE-123): only the voice endpoint at URL takes it.
type VoiceLogin struct {
	URL       string `json:"url"`
	Token     string `json:"token"`
	ExpiresAt string `json:"expires_at"`
}

// VoiceToken asks for a new voice token. While voice is not available the server answers 503
// (a *StatusError).
func (c *Client) VoiceToken(ctx context.Context) (VoiceLogin, error) {
	var out VoiceLogin
	err := c.do(ctx, http.MethodPost, "api/app/voice-token", nil, map[string]any{}, &out)
	return out, err
}

// DeviceAccess is this device's access setting on the server (REQ-BE-162).
type DeviceAccess struct {
	Revision string `json:"revision"`
	SSH      struct {
		Enabled        bool     `json:"enabled"`
		AuthorizedKeys []string `json:"authorized_keys"`
	} `json:"ssh"`
}

// DeviceAccess asks for this device's access setting, saying whether the device can apply it.
func (c *Client) DeviceAccess(ctx context.Context, canApply bool) (DeviceAccess, error) {
	var out DeviceAccess
	q := url.Values{"can_apply": {strconv.FormatBool(canApply)}}
	err := c.do(ctx, http.MethodGet, "api/app/device-access", q, nil, &out)
	return out, err
}

// EchoRelease is the Echo Show program on the server (REQ-BE-053); Version is "" when there is none.
type EchoRelease struct {
	Version    string `json:"version"`
	Size       int64  `json:"size"`
	SHA256     string `json:"sha256"`
	UploadedAt string `json:"uploaded_at"`
}

// EchoUpgrade asks which Echo Show program the server has.
func (c *Client) EchoUpgrade(ctx context.Context) (EchoRelease, error) {
	var out struct {
		Version    *string `json:"version"`
		Size       *int64  `json:"size"`
		SHA256     *string `json:"sha256"`
		UploadedAt *string `json:"uploaded_at"`
	}
	err := c.do(ctx, http.MethodGet, "api/app/echo-upgrade", c.bust(nil), nil, &out)
	r := EchoRelease{}
	if out.Version != nil {
		r.Version = *out.Version
	}
	if out.Size != nil {
		r.Size = *out.Size
	}
	if out.SHA256 != nil {
		r.SHA256 = *out.SHA256
	}
	if out.UploadedAt != nil {
		r.UploadedAt = *out.UploadedAt
	}
	return r, err
}

// EchoSignature is the release signature of the server's Echo Show program, as base64 text.
func (c *Client) EchoSignature(ctx context.Context) (string, error) {
	var b strings.Builder
	if err := c.Download(ctx, "api/app/echo-upgrade/signature", &b, 1024); err != nil {
		return "", err
	}
	return strings.TrimSpace(b.String()), nil
}

// ErrTooLarge is a download longer than its limit.
var ErrTooLarge = errors.New("api: download te groot")

// Download copies the body of path to w, at most limit bytes. It has no overall time limit (a
// program takes a while over Wi-Fi), only ctx's and the transport's connect and header timeouts.
func (c *Client) Download(ctx context.Context, path string, w io.Writer, limit int64) error {
	hc := c.HTTP
	if hc == nil {
		hc = http.DefaultClient
	}
	resp, err := c.send(ctx, &http.Client{Transport: hc.Transport}, http.MethodGet, path, c.bust(nil), nil)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	n, err := io.Copy(w, io.LimitReader(resp.Body, limit+1))
	if err != nil {
		return err
	}
	if n > limit {
		return ErrTooLarge
	}
	return nil
}

func (c *Client) do(ctx context.Context, method, path string, q url.Values, body, out any) error {
	hc := c.HTTP
	if hc == nil {
		hc = http.DefaultClient
	}
	resp, err := c.send(ctx, hc, method, path, q, body)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if out == nil {
		return nil
	}
	return json.NewDecoder(io.LimitReader(resp.Body, 32<<20)).Decode(out)
}

// send makes a request and gives the response of a 2xx answer, an error for any other.
func (c *Client) send(ctx context.Context, hc *http.Client, method, path string, q url.Values, body any) (*http.Response, error) {
	base := strings.TrimRight(strings.TrimSpace(c.BaseURL()), "/")
	if base == "" {
		return nil, errors.New("api: geen serveradres ingesteld")
	}
	u := base + "/" + path
	if len(q) > 0 {
		u += "?" + q.Encode()
	}
	var rd io.Reader
	if body != nil {
		b, err := json.Marshal(body)
		if err != nil {
			return nil, err
		}
		rd = bytes.NewReader(b)
	}
	req, err := http.NewRequestWithContext(ctx, method, u, rd)
	if err != nil {
		return nil, err
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	req.Header.Set("Accept", "application/json")
	req.Header.Set("Cache-Control", "no-cache")
	req.Header.Set("Pragma", "no-cache")
	if c.Token != nil {
		if t := c.Token(); t != "" {
			req.Header.Set("Authorization", "Bearer "+t)
		}
	}
	resp, err := hc.Do(req)
	if err != nil {
		return nil, err
	}
	var bad error
	switch {
	case resp.StatusCode == http.StatusUnauthorized:
		bad = ErrAuth
	case resp.StatusCode == http.StatusForbidden:
		bad = ErrForbidden
	case resp.StatusCode < 200 || resp.StatusCode > 299:
		bad = &StatusError{Code: resp.StatusCode}
	}
	if bad != nil {
		resp.Body.Close()
		return nil, bad
	}
	return resp, nil
}
