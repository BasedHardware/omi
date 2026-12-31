package integrationstail

import (
	"context"
	"encoding/json"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// CalendarStore owns tenant-fenced writes and coverage reads.
type CalendarStore interface {
	Upsert(context.Context, apix.Call, Meeting, time.Time) (string, error)
	Reconcile(context.Context, apix.Call, Snapshot, time.Time) (int, error)
	Onboard(context.Context, apix.Call, bool, time.Time) error
	Select(context.Context, apix.Call, string, []string) error
	Coverage(context.Context, apix.Call, time.Time, time.Time) ([]Interval, error)
}

// Meeting discards all client-supplied provenance.
type Meeting struct {
	ID           string        `json:"calendar_event_id"`
	Source       string        `json:"calendar_source"`
	Title        string        `json:"title"`
	Start        instant       `json:"start_time"`
	End          instant       `json:"end_time"`
	Platform     *string       `json:"platform"`
	Link         *string       `json:"meeting_link"`
	Notes        *string       `json:"notes"`
	Participants []Participant `json:"participants"`
}

// Participant is the client-supplied name and address only.
type Participant struct {
	Name  *string `json:"name" firestore:"name"`
	Email *string `json:"email" firestore:"email"`
}

// Snapshot contains the complete device event set within a clipped interval.
type Snapshot struct {
	Source string   `json:"calendar_source"`
	Start  instant  `json:"window_start"`
	End    instant  `json:"window_end"`
	Live   []string `json:"live_event_ids"`
}

type instant struct{ time.Time }

func parseTime(s string) (time.Time, error) {
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05", "2006-01-02 15:04:05", time.DateOnly} {
		if t, err := time.Parse(layout, s); err == nil {
			return t.UTC(), nil
		}
	}
	return time.Time{}, invalid()
}
func (t *instant) UnmarshalJSON(b []byte) error {
	var s string
	if err := json.Unmarshal(b, &s); err != nil {
		return err
	}
	v, err := parseTime(s)
	t.Time = v
	return err
}

func calendarFields(in apix.Input, list string, required ...string) *apix.Error {
	var fields result
	if len(in.Body) > 0 && json.Unmarshal(in.Body, &fields) != nil {
		return invalid()
	}
	if fields == nil {
		return apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	var issues []apix.Issue
	for _, k := range required {
		if v, ok := fields[k]; !ok {
			issues = append(issues, apix.Issue{Type: "missing", Loc: []any{"body", k}, Msg: "Field required", Input: fields})
		} else if v == nil {
			kind, msg := "string_type", "Input should be a valid string"
			if strings.HasSuffix(k, "_time") || strings.HasPrefix(k, "window_") {
				kind, msg = "datetime_type", "Input should be a valid datetime"
			}
			issues = append(issues, apix.Issue{Type: kind, Loc: []any{"body", k}, Msg: msg})
		}
	}
	if raw, present := fields[list]; present {
		values, ok := raw.([]any)
		switch {
		case !ok:
			issues = append(issues, apix.Issue{Type: "list_type", Loc: []any{"body", list}, Msg: "Input should be a valid list", Input: raw})
		case list == "live_event_ids" && len(values) > 5000:
			issues = append(issues, apix.Issue{Type: "too_long", Loc: []any{"body", list}, Msg: "List should have at most 5000 items after validation", Input: raw, Context: result{"field_type": "List", "max_length": 5000, "actual_length": len(values)}})
		default:
			issues = append(issues, calendarItems(list, values)...)
		}
	}
	if len(issues) > 0 {
		return apix.Invalid(issues...)
	}
	return nil
}

func calendarItems(list string, values []any) []apix.Issue {
	var issues []apix.Issue
	for i, v := range values {
		_, str := v.(string)
		_, obj := v.(result)
		issue := apix.Issue{Loc: []any{"body", list, i}, Input: v}
		switch {
		case list == "live_event_ids" && !str:
			issue.Type, issue.Msg = "string_type", "Input should be a valid string"
		case list == "participants" && !obj:
			issue.Type, issue.Msg = "model_attributes_type", "Input should be a valid dictionary or object to extract fields from"
		default:
			continue
		}
		issues = append(issues, issue)
	}
	return issues
}

func decodeMeeting(in apix.Input) (Meeting, *apix.Error) {
	m := Meeting{Participants: []Participant{}}
	if bad := calendarFields(in, "participants", "calendar_event_id", "calendar_source", "title", "start_time", "end_time"); bad != nil {
		return m, bad
	}
	if json.Unmarshal(in.Body, &m) != nil || m.Start.IsZero() || m.End.IsZero() {
		return m, invalid()
	}
	if !m.End.After(m.Start.Time) {
		return m, reject(422, "end_time must be after start_time")
	}
	return m, nil
}
func decodeSnapshot(in apix.Input) (Snapshot, *apix.Error) {
	s := Snapshot{Live: []string{}}
	if bad := calendarFields(in, "live_event_ids", "calendar_source", "window_start", "window_end"); bad != nil {
		return s, bad
	}
	if json.Unmarshal(in.Body, &s) != nil || s.Start.IsZero() || s.End.IsZero() || s.Live == nil || len(s.Live) > 5000 {
		return s, invalid()
	}
	if s.Source != "ios_calendar" && s.Source != "android_calendar" {
		return s, reject(422, "calendar_source must be a device calendar")
	}
	return s, nil
}

type result = map[string]any

func (p Ports) store(ctx context.Context, c apix.Call, m Meeting) (result, error) {
	id, err := p.Calendar.Upsert(ctx, c, m, p.Clock.Now().UTC())
	return result{"meeting_id": id, "calendar_event_id": m.ID, "message": "Meeting stored successfully"}, err
}

const month = 31 * 24 * time.Hour

func (p Ports) reconcile(ctx context.Context, c apix.Call, s Snapshot) (result, error) {
	now := p.Clock.Now().UTC()
	if s.Start.Before(now) {
		s.Start.Time = now
	}
	if s.End.After(now.Add(month)) {
		s.End.Time = now.Add(month)
	}
	if !s.End.After(s.Start.Time) {
		return result{"removed": 0}, nil
	}
	n, err := p.Calendar.Reconcile(ctx, c, s, now)
	return result{"removed": n}, err
}
func (p Ports) onboarding(skip bool) apix.HandlerFunc {
	return apix.NoInputJSON(func(ctx context.Context, c apix.Call) (result, error) {
		key := "reset"
		if skip {
			key = "skipped"
		}
		return result{key: true}, p.Calendar.Onboard(ctx, c, skip, p.Clock.Now().UTC())
	})
}
func (p Ports) calendarRoutes() []apix.Route {
	selection := func(method string, h apix.HandlerFunc) apix.Route {
		size := apix.BodyNone
		if method == "PUT" {
			size = 256 << 10
		}
		return limited(route(method, "/v1/calendar/google/calendars", size, h), "google_calendar:selection", 10, time.Minute, apix.OutageAllow)
	}
	events := route("GET", "/v1/calendar/google/events", apix.BodyNone, apix.Typed(eventQuery, p.events, body[[]Event]))
	events.Policy.Headers = []string{"X-App-Platform", "X-App-Version", "X-App-Build"}
	return []apix.Route{
		route("POST", "/v1/calendar/meetings", 2<<20, apix.Typed(decodeMeeting, p.store, body[result])),
		route("POST", "/v1/calendar/meetings/reconcile", 2<<20, apix.Typed(decodeSnapshot, p.reconcile, body[result])),
		route("POST", "/v1/calendar/onboarding/skip", apix.BodyNone, p.onboarding(true)),
		route("POST", "/v1/calendar/onboarding/reset", apix.BodyNone, p.onboarding(false)),
		selection("GET", apix.NoInputJSON(p.catalog)), selection("PUT", apix.Typed(update, p.save, body[Catalog])), events,
		route("GET", "/v1/calendar/capture-gaps", apix.BodyNone, apix.Typed(gapQuery, p.gaps, body[[]result])),
	}
}

// MeetingUnit leaves calendar reads with integrations.
func MeetingUnit(store CalendarStore, clk clock.Clock) apix.Unit {
	routes := (Ports{Calendar: store, Clock: clk}).calendarRoutes()
	routes = slices.DeleteFunc(routes, func(r apix.Route) bool {
		return r.Pattern != "/v1/calendar/meetings" && r.Pattern != "/v1/calendar/meetings/reconcile"
	})
	for i := range routes {
		routes[i].Policy.AuthActivity = apix.AuthWithActivityHooks
	}
	return apix.Unit{Name: "calendar-meetings", Reasons: Reasons(), Routes: routes}
}
