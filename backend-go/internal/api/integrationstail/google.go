package integrationstail

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Google resolves the owner's credentials. Expiry is signaled with ErrExpired.
type Google interface {
	Catalog(context.Context, apix.Call) (Catalog, error)
	Events(context.Context, apix.Call, EventQuery) ([]Event, error)
	Refresh(context.Context, apix.Call) error
	Invalidate(context.Context, apix.Call) error
}

// ErrExpired triggers one refresh and one retry.
var ErrExpired = errors.New("calendar access expired")

// Catalog binds preferences to a verified primary calendar.
type Catalog struct {
	Account   string     `json:"account_id"`
	Calendars []Calendar `json:"calendars"`
	Selected  []string   `json:"selected_ids"`
	Write     string     `json:"write_calendar_id"`
}

// Calendar describes a readable or previously selected calendar.
type Calendar struct {
	ID        string `json:"id"`
	Name      string `json:"name"`
	Primary   bool   `json:"primary"`
	Available bool   `json:"available"`
}

// EventQuery uses zero times for omitted bounds.
type EventQuery struct {
	Start, End                       time.Time
	Limit                            int
	Search, Platform, Version, Build string
}

// Event holds normalized provider fields. Attendance is used only for gap decisions.
type Event struct {
	ID          string    `json:"event_id"`
	Title       string    `json:"title"`
	Start       time.Time `json:"start_time"`
	End         time.Time `json:"end_time"`
	Attendees   []string  `json:"attendees"`
	Emails      []string  `json:"attendee_emails"`
	Link        *string   `json:"html_link"`
	Location    string    `json:"location"`
	Description string    `json:"description"`
	AllDay      bool      `json:"all_day"`
	Excluded    bool      `json:"-"`
	Status      string    `json:"-"`
}

// Interval represents one kept conversation.
type Interval struct{ Start, End time.Time }

func googleRead[T any](ctx context.Context, c apix.Call, g Google, read func(context.Context, apix.Call) (T, error)) (T, error) {
	v, err := read(ctx, c)
	if !errors.Is(err, ErrExpired) {
		return v, err
	}
	if g.Refresh(ctx, c) != nil {
		return v, reject(401, "Google Calendar authentication expired. Please reconnect.")
	}
	return read(ctx, c)
}
func (p Ports) catalog(ctx context.Context, c apix.Call) (Catalog, error) {
	v, err := googleRead(ctx, c, p.Google, p.Google.Catalog)
	if errors.Is(err, context.DeadlineExceeded) {
		return v, reject(504, "Calendar list timed out. Please try again.")
	}
	if err != nil && !isResponse(err) {
		return v, reject(502, "Calendar list unavailable. Please try again.")
	}
	if v.Write == "" {
		v.Write = "primary"
	}
	return v, err
}
func isResponse(err error) bool { var e *apix.Error; return errors.As(err, &e) }

type selection struct {
	Account string   `json:"account_id"`
	IDs     []string `json:"selected_ids"`
}

func update(in apix.Input) (selection, *apix.Error) {
	var s selection
	if json.Unmarshal(in.Body, &s) != nil || len(s.IDs) < 1 || len(s.IDs) > 25 {
		return s, invalid()
	}
	for _, id := range append(s.IDs, s.Account) {
		if id == "" || utf8.RuneCountInString(id) > 1024 {
			return s, invalid()
		}
	}
	return s, nil
}
func (p Ports) save(ctx context.Context, c apix.Call, s selection) (Catalog, error) {
	v, err := p.catalog(ctx, c)
	if err != nil {
		return v, err
	}
	if v.Account != s.Account {
		return v, reject(409, "Google account changed. Reload the calendar list before saving.")
	}
	allowed := map[string]bool{}
	for _, id := range v.Selected {
		allowed[id] = true
	}
	for _, row := range v.Calendars {
		if row.Available {
			allowed[row.ID] = true
		}
	}
	v.Selected = []string{}
	for _, id := range s.IDs {
		if !allowed[id] {
			return v, reject(409, "A selected calendar is unavailable. Reload and choose readable calendars.")
		}
		if !slices.Contains(v.Selected, id) {
			v.Selected = append(v.Selected, id)
		}
	}
	if err = p.Calendar.Select(ctx, c, v.Account, v.Selected); err != nil {
		return v, err
	}
	return v, p.Google.Invalidate(ctx, c)
}
func queryIssue(key string) *apix.Error {
	return apix.Invalid(apix.Issue{Type: "value_error", Loc: []any{"query", key}, Msg: "Invalid query parameter"})
}
func eventQuery(in apix.Input) (EventQuery, *apix.Error) {
	n, err := strconv.Atoi(query(in, "max_results", "20"))
	q := EventQuery{Limit: n, Search: query(in, "q", ""), Platform: in.Header("X-App-Platform"), Version: in.Header("X-App-Version"), Build: in.Header("X-App-Build")}
	if err != nil || n < 1 || n > 500 {
		return q, queryIssue("max_results")
	}
	for key, dst := range map[string]*time.Time{"time_min": &q.Start, "time_max": &q.End} {
		if len(in.Query(key)) > 0 {
			*dst, err = parseTime(query(in, key, ""))
			if err != nil {
				return q, queryIssue(key)
			}
		}
	}
	if !q.Start.IsZero() && !q.End.IsZero() && !q.End.After(q.Start) {
		return q, reject(400, "time_max must be after time_min")
	}
	return q, nil
}
func gapQuery(in apix.Input) (EventQuery, *apix.Error) {
	start, a := parseTime(query(in, "start", ""))
	end, b := parseTime(query(in, "end", ""))
	q := EventQuery{Start: start, End: end, Limit: 250}
	if a != nil {
		return q, queryIssue("start")
	}
	if b != nil {
		return q, queryIssue("end")
	}
	if !end.After(start) {
		return q, reject(400, "end must be after start")
	}
	if end.Sub(start) > month {
		return q, reject(400, "window too large (max 31 days)")
	}
	return q, nil
}
func truncate(s string, n int) string { r := []rune(s); return string(r[:min(n, len(r))]) }
func (p Ports) events(ctx context.Context, c apix.Call, q EventQuery) ([]Event, error) {
	rows, err := googleRead(ctx, c, p.Google, func(ctx context.Context, c apix.Call) ([]Event, error) { return p.Google.Events(ctx, c, q) })
	if err != nil && !isResponse(err) {
		return nil, reject(500, "Failed to fetch calendar events from provider.")
	}
	out := []Event{}
	for _, e := range rows[:min(q.Limit, len(rows))] {
		if e.Start.IsZero() || e.End.IsZero() {
			continue
		}
		e.Location = truncate(e.Location, 200)
		e.Description = truncate(e.Description, 300)
		if e.Attendees == nil {
			e.Attendees = []string{}
		}
		if e.Emails == nil {
			e.Emails = []string{}
		}
		out = append(out, e)
	}
	return out, err
}
func uncovered(e Event, windows []Interval) bool {
	d := e.End.Sub(e.Start)
	if e.AllDay || e.Excluded || d <= 0 || d > 8*time.Hour || e.Status != "" && !strings.EqualFold(strings.TrimSpace(e.Status), "confirmed") {
		return false
	}
	for _, w := range windows {
		start, end := e.Start, e.End
		if w.Start.After(start) {
			start = w.Start
		}
		if w.End.Before(end) {
			end = w.End
		}
		if end.Sub(start) >= 10*time.Second {
			return false
		}
	}
	return true
}
func (p Ports) gaps(ctx context.Context, c apix.Call, q EventQuery) ([]result, error) {
	events, err := p.events(ctx, c, q)
	if err != nil {
		return nil, err
	}
	windows, err := p.Calendar.Coverage(ctx, c, q.Start.Add(-24*time.Hour), q.End)
	if err != nil {
		return nil, err
	}
	out := []result{}
	for _, e := range events {
		if uncovered(e, windows) {
			out = append(out, result{"event_id": e.ID, "title": e.Title, "start_time": e.Start, "end_time": e.End, "status": "confirmed", "coverage": "not_captured"})
		}
	}
	return out, nil
}
