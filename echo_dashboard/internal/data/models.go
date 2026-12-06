// Package data holds the dashboard's data as the backend sends it and the plain logic around it, ported
// from dashboard_app's data package: the models, week dates, the day tracker and how a task that needs
// approval shows. Nothing here does I/O.
package data

import (
	"strconv"
	"strings"
)

// Dashboard is what one screen shows: today's tasks and one week of the calendar.
type Dashboard struct {
	Todo     []TodoItem
	WeekDays []WeekDay
	Calendar []PersonCalendar
}

// TodoItem is one of today's tasks.
type TodoItem struct {
	ID           string
	Title        string
	Description  string
	Icon         string
	Completed    bool
	PersonID     *int
	ProfileColor string
	// Reported and waiting for a parent's approval (REQ-DSH-026, REQ-BE-035).
	WaitingForApproval bool
	NeedsApproval      bool
}

// WeekDay is one column of the week calendar, with its Dutch day name and date as the backend formats
// them.
type WeekDay struct {
	Day  string `json:"day"`
	Date string `json:"date"`
	ISO  string `json:"iso"`
}

// CalendarItem is one agenda item in a person's day.
type CalendarItem struct {
	Text       string `json:"text"`
	Color      string `json:"color,omitempty"`
	ColorLabel string `json:"color_label,omitempty"`
	Title      string `json:"title,omitempty"`
	StartTime  string `json:"start_time,omitempty"`
	EndTime    string `json:"end_time,omitempty"`
}

// DisplayTitle is the title, or the text when there is no title.
func (c CalendarItem) DisplayTitle() string {
	if t := strings.TrimSpace(c.Title); t != "" {
		return c.Title
	}
	return strings.TrimSpace(c.Text)
}

// DigitalTimeSuffix is "(start-end)", "(start)" or "(tot end)", or "" without times. Only an end time
// is the last day of a multi-day item (REQ-BE-111).
func (c CalendarItem) DigitalTimeSuffix() string {
	start, end := strings.TrimSpace(c.StartTime), strings.TrimSpace(c.EndTime)
	switch {
	case start != "" && end != "":
		return "(" + c.StartTime + "-" + c.EndTime + ")"
	case start != "":
		return "(" + c.StartTime + ")"
	case end != "":
		return "(tot " + c.EndTime + ")"
	}
	return ""
}

// HasStartTime is true for a valid clock time H:MM or HH:MM.
func (c CalendarItem) HasStartTime() bool {
	parts := strings.Split(strings.TrimSpace(c.StartTime), ":")
	if len(parts) != 2 {
		return false
	}
	h, err1 := strconv.Atoi(parts[0])
	m, err2 := strconv.Atoi(parts[1])
	return err1 == nil && err2 == nil && h >= 0 && h <= 23 && m >= 0 && m <= 59
}

// DayViewLess orders the day view: items without a time first, then by start time.
func DayViewLess(a, b CalendarItem) bool {
	at, bt := a.HasStartTime(), b.HasStartTime()
	if at != bt {
		return !at
	}
	return strings.TrimSpace(a.StartTime) < strings.TrimSpace(b.StartTime)
}

// PersonCalendar is one row of the week calendar.
type PersonCalendar struct {
	Name      string         `json:"name"`
	Monday    []CalendarItem `json:"monday"`
	Tuesday   []CalendarItem `json:"tuesday"`
	Wednesday []CalendarItem `json:"wednesday"`
	Thursday  []CalendarItem `json:"thursday"`
	Friday    []CalendarItem `json:"friday"`
	Saturday  []CalendarItem `json:"saturday"`
	Sunday    []CalendarItem `json:"sunday"`
}

// EventsForDay gives the items of day 0 (Monday) to 6 (Sunday), or nil for another index.
func (p PersonCalendar) EventsForDay(i int) []CalendarItem {
	switch i {
	case 0:
		return p.Monday
	case 1:
		return p.Tuesday
	case 2:
		return p.Wednesday
	case 3:
		return p.Thursday
	case 4:
		return p.Friday
	case 5:
		return p.Saturday
	case 6:
		return p.Sunday
	}
	return nil
}

// WeekCalendar is one cached week.
type WeekCalendar struct {
	WeekDays []WeekDay        `json:"weekDays"`
	Calendar []PersonCalendar `json:"calendar"`
}

// CachedTask is a task occurrence on one date, as kept in the cache.
type CachedTask struct {
	ID                 string `json:"id"`
	Title              string `json:"title"`
	Description        string `json:"description"`
	Icon               string `json:"icon"`
	Completed          bool   `json:"completed"`
	PersonID           *int   `json:"person_id"`
	ProfileColor       string `json:"profile_color,omitempty"`
	Date               string `json:"date"`
	WaitingForApproval bool   `json:"waiting_for_approval"`
	NeedsApproval      bool   `json:"needs_approval"`
}

// TodoItem is the task as the screen shows it.
func (t CachedTask) TodoItem() TodoItem {
	return TodoItem{
		ID: t.ID, Title: t.Title, Description: t.Description, Icon: t.Icon, Completed: t.Completed,
		PersonID: t.PersonID, ProfileColor: t.ProfileColor,
		WaitingForApproval: t.WaitingForApproval, NeedsApproval: t.NeedsApproval,
	}
}

// Bundle is everything the dashboard keeps between runs: tasks by date and calendar weeks by Monday.
type Bundle struct {
	Tasks []CachedTask            `json:"tasks"`
	Weeks map[string]WeekCalendar `json:"weeks"`
}
