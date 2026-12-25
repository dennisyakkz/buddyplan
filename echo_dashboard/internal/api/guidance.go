package api

import (
	"bytes"
	"context"
	"net/http"
	"net/url"
	"strconv"
	"strings"
)

// Guidance is what the server says each person is to do now (REQ-BE-187).
type Guidance struct {
	Revision string           `json:"revision"`
	Date     string           `json:"date"`
	Persons  []GuidancePerson `json:"persons"`
}

// GuidancePerson is one person's 'now', 'next' and choices, and how to show them.
type GuidancePerson struct {
	PersonID int              `json:"person_id"`
	Name     string           `json:"name"`
	Now      *Occurrence      `json:"now"`
	Next     *Occurrence      `json:"next"`
	Choices  []Occurrence     `json:"choices"`
	Coming   []Occurrence     `json:"coming"`
	Settings GuidanceSettings `json:"settings"`
	Signal   int              `json:"signal"`
}

// GuidanceSettings are the person's support profile settings for showing 'now' (REQ-BE-186).
type GuidanceSettings struct {
	NowDisplay string `json:"now_display"` // card | full
	NowAuto    bool   `json:"now_auto"`
	Chooser    string `json:"chooser"` // system | resident
	ShowNext   bool   `json:"show_next"`
	Tone       string `json:"tone"` // rustig | direct | speels
}

// Occurrence is a task on a day, as guidance sees it.
type Occurrence struct {
	TaskID        int     `json:"task_id"`
	Date          string  `json:"date"`
	Title         string  `json:"title"`
	Icon          string  `json:"icon"`
	State         string  `json:"state"`
	StepMode      string  `json:"step_mode"` // steps | explain, "" without steps
	Steps         []Step  `json:"steps"`
	CurrentStep   *int    `json:"current_step"`
	StepStartedAt string  `json:"step_started_at"`
	DueAt         string  `json:"due_at"`
	Deadline      string  `json:"deadline"`
	LaterAllowed  bool    `json:"later_allowed"`
	LaterMinutes  int     `json:"later_minutes"`
	Asking        bool    `json:"asking"`
	Cant          *string `json:"cant"`
	Helper        *string `json:"helper"`
}

// Step is one step of a step plan.
type Step struct {
	ID           int     `json:"id"`
	Text         string  `json:"text"`
	Icon         *string `json:"icon"`
	PhotoURL     *string `json:"photo_url"`
	TimerSeconds *int    `json:"timer_seconds"`
}

// Guidance asks for the persons' 'now'.
func (c *Client) Guidance(ctx context.Context) (Guidance, error) {
	var out Guidance
	err := c.do(ctx, http.MethodGet, "api/guidance", nil, nil, &out)
	return out, err
}

// ActionResult is the server's answer to an action.
type ActionResult struct {
	Status  string `json:"status"` // ok, done or waiting
	Minutes int    `json:"minutes"`
}

// GuidanceAction carries out an action of REQ-BE-187 on a task's occurrence of date.
func (c *Client) GuidanceAction(ctx context.Context, taskID int, action, date string) (ActionResult, error) {
	var out ActionResult
	q := url.Values{}
	if date != "" {
		q.Set("date", date)
	}
	err := c.do(ctx, http.MethodPost, "api/guidance/"+strconv.Itoa(taskID)+"/"+action, q, nil, &out)
	return out, err
}

// Announcement is something for the device to say (REQ-BE-188).
type Announcement struct {
	ID        int    `json:"id"`
	PersonID  int    `json:"person_id"`
	Kind      string `json:"kind"`
	Sound     string `json:"sound"`
	Text      string `json:"text"`
	Priority  string `json:"priority"`
	ExpiresAt string `json:"expires_at"`
	SpeechURL string `json:"speech_url"`
}

// Announcements asks for this device's new announcements of these persons.
func (c *Client) Announcements(ctx context.Context, deviceID string, personIDs []int) ([]Announcement, error) {
	ids := make([]string, len(personIDs))
	for i, id := range personIDs {
		ids[i] = strconv.Itoa(id)
	}
	var out struct {
		Announcements []Announcement `json:"announcements"`
	}
	q := url.Values{"device_id": {deviceID}, "person_ids": {strings.Join(ids, ",")}}
	err := c.do(ctx, http.MethodGet, "api/app/announcements", q, nil, &out)
	return out.Announcements, err
}

// AnnouncementResult reports what became of an announcement on this device.
func (c *Client) AnnouncementResult(ctx context.Context, id int, deviceID, status, reason string) error {
	body := map[string]string{"device_id": deviceID, "status": status, "reason": reason}
	return c.do(ctx, http.MethodPost, "api/app/announcements/"+strconv.Itoa(id)+"/result", nil, body, nil)
}

// Fetch downloads a server path such as a speech file or a step photo, at most limit bytes.
func (c *Client) Fetch(ctx context.Context, path string, limit int64) ([]byte, error) {
	var b bytes.Buffer
	err := c.Download(ctx, strings.TrimPrefix(path, "/"), &b, limit)
	return b.Bytes(), err
}
