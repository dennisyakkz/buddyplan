package data

// DayTracker remembers which day the screen marks as today (REQ-DSH-006). The dashboard runs for weeks
// without a restart, and a new day does not always change the data, so the screen asks whether its
// "today" is outdated instead of waiting for a data change.
type DayTracker struct {
	today func() string
	shown string
}

// NewDayTracker tracks against today, which gives the clock's ISO date.
func NewDayTracker(today func() string) *DayTracker { return &DayTracker{today: today} }

// MarkShown is called when the screen is drawn; it returns the day to mark as today.
func (d *DayTracker) MarkShown() string {
	d.shown = d.today()
	return d.shown
}

// IsOutdated is true when the screen was drawn on an earlier day than the clock's.
func (d *DayTracker) IsOutdated() bool { return d.shown != "" && d.shown != d.today() }

// TodoState is how a task shows (REQ-DSH-022, REQ-DSH-026).
type TodoState int

const (
	Open TodoState = iota
	Waiting
	Done
)

// The approval texts, as on the tablet.
const (
	WaitingLabel        = "Wacht op bevestiging"
	WaitingMessage      = "Deze taak wacht op bevestiging."
	AfterReportMessage  = "De taak wordt na bevestiging afgemeld"
	notAllowedMessage   = "Je mag deze taak niet afvinken."
	completeFailMessage = "Afvinken is niet gelukt. Probeer het later opnieuw."
)

// State says whether a task is open, waiting for approval or done; done wins over a stale waiting flag.
func State(t TodoItem) TodoState {
	switch {
	case t.Completed:
		return Done
	case t.WaitingForApproval:
		return Waiting
	}
	return Open
}

// OffersDoneButton is true only for an open task: a waiting one can't be approved on the dashboard.
func OffersDoneButton(t TodoItem) bool { return State(t) == Open }

// Completion is the outcome of tapping 'done'.
type Completion int

const (
	CompletedDone Completion = iota
	CompletedWaiting
	CompletionNotAllowed
	CompletionFailed
)

// CompletionOf reads the backend's status; an older backend sends none, which means done.
func CompletionOf(status string) Completion {
	if status == "waiting" {
		return CompletedWaiting
	}
	return CompletedDone
}

// MessageAfter is what to tell the user after tapping 'done', or "" when nothing needs saying.
func MessageAfter(c Completion) string {
	switch c {
	case CompletedWaiting:
		return AfterReportMessage
	case CompletionNotAllowed:
		return notAllowedMessage
	case CompletionFailed:
		return completeFailMessage
	}
	return ""
}
