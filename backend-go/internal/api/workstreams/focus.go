// Package workstreams serves the owner-scoped workflow APIs.
package workstreams

import (
	"context"
	"encoding/json"
	"errors"
	"math"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const dayFormat = "2006-01-02"

var focusDatePattern = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}$`)

// FocusScanLimit bounds the refill scan after the requested offset.
const FocusScanLimit = 5000

// ErrFocusMissing reports that the owner has no session with the requested ID.
var ErrFocusMissing = errors.New("focus session missing")

// FocusInput is a validated request to record a session.
type FocusInput struct {
	Status      string
	App         string
	Description string
	Message     *string
	Duration    *int
}

// FocusPage selects stored rows by UTC day and offset.
type FocusPage struct {
	Day    *time.Time
	Limit  int
	Offset int
}

// FocusSession is the response projection of one session.
type FocusSession struct {
	ID          string    `json:"id"`
	Status      string    `json:"status"`
	App         string    `json:"app_or_site"`
	Description string    `json:"description"`
	Message     *string   `json:"message"`
	CreatedAt   time.Time `json:"created_at"`
	Duration    *int      `json:"duration_seconds"`
}

// FocusStore provides fenced access to an owner’s focus data.
type FocusStore interface {
	CreateFocus(context.Context, apix.Call, FocusInput) (FocusSession, error)
	ListFocus(context.Context, apix.Call, FocusPage) ([]FocusSession, error)
	DeleteFocus(context.Context, apix.Call, string) error
}

type distraction struct {
	App     string `json:"app_or_site"`
	Seconds int    `json:"total_seconds"`
	Count   int    `json:"count"`
}

type focusStats struct {
	Date              string        `json:"date"`
	FocusedMinutes    int           `json:"focused_minutes"`
	DistractedMinutes int           `json:"distracted_minutes"`
	Count             int           `json:"session_count"`
	Focused           int           `json:"focused_count"`
	Distracted        int           `json:"distracted_count"`
	Top               []distraction `json:"top_distractions"`
}

// Ports groups the capabilities the workstream unit calls.
type Ports struct {
	Focus       FocusStore
	Attention   AttentionStore
	Events      EventStore
	Checkpoints CheckpointStore
	Artifacts   ArtifactStore
	Workstreams WorkstreamStore
	Association AssociationIndex
}

// Unit builds the API route declarations.
func Unit(ports Ports, c clock.Clock) apix.Unit {
	unit := apix.Unit{Name: "workstreams", Reasons: Reasons(), Routes: []apix.Route{
		{Method: "POST", Pattern: "/v1/focus-sessions", Policy: focusPolicy(64 << 10), Handle: apix.Typed(decodeFocus, ports.Focus.CreateFocus, jsonResponse[FocusSession])},
		{Method: "GET", Pattern: "/v1/focus-sessions", Policy: readPolicy(), Handle: apix.Typed(decodeFocusPage, ports.Focus.ListFocus, jsonResponse[[]FocusSession])},
		{Method: "DELETE", Pattern: "/v1/focus-sessions/{session_id}", Policy: focusPolicy(apix.BodyNone), Handle: apix.Typed(
			func(in apix.Input) (string, *apix.Error) { return in.Path("session_id"), nil },
			func(ctx context.Context, call apix.Call, id string) (map[string]string, error) {
				err := ports.Focus.DeleteFocus(ctx, call, id)
				if errors.Is(err, ErrFocusMissing) {
					return nil, &apix.Error{Status: 404, Reason: reasonFocusMissing, Detail: "Focus session not found"}
				}
				return map[string]string{"status": "ok"}, err
			}, jsonResponse[map[string]string])},
		{Method: "GET", Pattern: "/v1/focus-stats", Policy: readPolicy(), Handle: apix.Typed(decodeFocusDay,
			func(ctx context.Context, call apix.Call, day *time.Time) (focusStats, error) {
				if day == nil {
					today := c.Now().UTC().Truncate(24 * time.Hour)
					day = &today
				}
				sessions, err := ports.Focus.ListFocus(ctx, call, FocusPage{Day: day, Limit: FocusScanLimit})
				return summarizeFocus(*day, sessions), err
			}, jsonResponse[focusStats])},
	}}
	unit.Routes = append(unit.Routes, attentionRoutes(ports.Attention)...)
	unit.Routes = append(unit.Routes, eventRoutes(ports.Events)...)
	unit.Routes = append(unit.Routes, checkpointRoutes(ports.Checkpoints)...)
	unit.Routes = append(unit.Routes, artifactRoutes(ports.Artifacts)...)
	if ports.Workstreams != nil && ports.Association != nil {
		unit.Routes = append(unit.Routes, patchRoute(ports.Workstreams, ports.Association))
	}
	return unit
}

// Python's direct and canonical task dependencies both call get_current_user_uid.
func readPolicy() apix.Policy {
	p := focusPolicy(apix.BodyNone)
	p.Effect, p.AuthActivity = apix.EffectPureRead, apix.AuthWithActivityHooks
	return p
}

func focusPolicy(bytes int64) apix.Policy {
	return apix.Policy{Effect: apix.EffectMutation, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: bytes, JSONBody: bytes != apix.BodyNone, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainUserProfile}
}

func jsonResponse[T any](body T) apix.Output { return apix.Output{Body: body} }

func decodeFocus(in apix.Input) (FocusInput, *apix.Error) {
	d, refused := requestBody(in.Body)
	if refused != nil {
		return FocusInput{}, refused
	}
	var result FocusInput
	if status := d.text("status", 0, math.MaxInt, true); status != nil {
		result.Status = *status
		if *status != "focused" && *status != "distracted" {
			d.add("status", "string_pattern_mismatch", "String should match pattern '^(focused|distracted)$'")
		}
	}
	if value := d.text("app_or_site", 1, 500, true); value != nil {
		result.App = *value
	}
	if value := d.text("description", 1, 5000, true); value != nil {
		result.Description = *value
	}
	result.Message = d.text("message", 0, 5000, false)
	result.Duration = d.duration()
	if len(d.issues) > 0 {
		return FocusInput{}, apix.Invalid(d.issues...)
	}
	return result, nil
}

func (d *bodyDecoder) duration() *int {
	raw := d.payload["duration_seconds"]
	if raw == nil {
		return nil
	}
	if boolean, ok := raw.(bool); ok {
		value := 0
		if boolean {
			value = 1
		}
		return &value
	}
	number, err := strconv.ParseFloat(strings.TrimSpace(pythonString(raw)), 64)
	switch {
	case err != nil || math.IsNaN(number) || math.Trunc(number) != number:
		d.add("duration_seconds", "int_parsing", "Input should be a valid integer")
	case number < 0:
		d.add("duration_seconds", "greater_than_equal", "Input should be greater than or equal to 0")
	case number > 86400:
		d.add("duration_seconds", "less_than_equal", "Input should be less than or equal to 86400")
	default:
		value := int(number)
		return &value
	}
	return nil
}

func decodeFocusDay(in apix.Input) (*time.Time, *apix.Error) {
	values := in.Query("date")
	if len(values) == 0 {
		return nil, nil
	}
	raw := values[len(values)-1]
	if !focusDatePattern.MatchString(raw) {
		return nil, apix.Invalid(apix.Issue{Type: "string_pattern_mismatch", Loc: []any{"query", "date"}, Input: raw, Msg: "String should match pattern '" + focusDatePattern.String() + "'"})
	}
	day, err := time.Parse(dayFormat, raw)
	if err != nil || day.Year() == 0 {
		return nil, &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: "Invalid date: expected a real YYYY-MM-DD date"}
	}
	return &day, nil
}

func decodeFocusPage(in apix.Input) (FocusPage, *apix.Error) {
	page := FocusPage{Limit: 100}
	var issues []apix.Issue
	for _, field := range []struct {
		name     string
		target   *int
		min, max int
	}{
		{"limit", &page.Limit, 1, 1000}, {"offset", &page.Offset, 0, math.MaxInt},
	} {
		values := in.Query(field.name)
		if len(values) == 0 {
			continue
		}
		value, issue := queryInteger(in, field.name, int64(field.min), int64(field.max))
		if issue != nil {
			issues = append(issues, *issue)
			continue
		}
		*field.target = int(value)
	}
	if len(issues) > 0 {
		return FocusPage{}, apix.Invalid(issues...)
	}
	var err *apix.Error
	page.Day, err = decodeFocusDay(in)
	return page, err
}

func summarizeFocus(day time.Time, sessions []FocusSession) focusStats {
	stats := focusStats{Date: day.Format(dayFormat), Top: []distraction{}}
	var focused, distracted int
	byApp := map[string]int{}
	for _, session := range sessions {
		switch session.Status {
		case "focused":
			stats.Focused++
			if session.Duration != nil {
				focused += *session.Duration
			}
		case "distracted":
			stats.Distracted++
			seconds := 60
			if session.Duration != nil {
				seconds = *session.Duration
			}
			index, found := byApp[session.App]
			if !found {
				index = len(stats.Top)
				byApp[session.App] = index
				stats.Top = append(stats.Top, distraction{App: session.App})
			}
			stats.Top[index].Seconds += seconds
			stats.Top[index].Count++
			distracted += seconds
		}
	}
	sort.SliceStable(stats.Top, func(i, j int) bool { return stats.Top[i].Seconds > stats.Top[j].Seconds })
	stats.Top = stats.Top[:min(5, len(stats.Top))]
	stats.Count = stats.Focused + stats.Distracted
	stats.FocusedMinutes = focused / 60
	stats.DistractedMinutes = distracted / 60
	return stats
}

// Pydantic prints six fractional digits when the timestamp has microseconds.
// Apply this only to wire fields, leaving native Firestore timestamps intact.
func wireTime(t time.Time) string {
	layout := "2006-01-02T15:04:05"
	if t.Nanosecond()/1000 != 0 {
		layout += ".000000"
	}
	return t.Format(layout + "Z07:00")
}
func optionalTime(t *time.Time) *string {
	if t == nil {
		return nil
	}
	value := wireTime(*t)
	return &value
}

// MarshalJSON formats FocusSession timestamps like the response model.
func (v FocusSession) MarshalJSON() ([]byte, error) {
	type plain FocusSession
	return json.Marshal(struct {
		plain
		CreatedAt string `json:"created_at"`
	}{plain(v), wireTime(v.CreatedAt)})
}

// MarshalJSON formats AttentionItem timestamps like the response model.
func (v AttentionItem) MarshalJSON() ([]byte, error) {
	type plain AttentionItem
	return json.Marshal(struct {
		plain
		CreatedAt string  `json:"created_at"`
		StartedAt *string `json:"started_at"`
	}{plain(v), wireTime(v.CreatedAt), optionalTime(v.StartedAt)})
}

// MarshalJSON formats Event timestamps like the response model.
func (v Event) MarshalJSON() ([]byte, error) {
	type plain Event
	return json.Marshal(struct {
		plain
		CreatedAt string `json:"created_at"`
	}{plain(v), wireTime(v.CreatedAt)})
}

// MarshalJSON formats Artifact timestamps like the response model.
func (v Artifact) MarshalJSON() ([]byte, error) {
	type plain Artifact
	return json.Marshal(struct {
		plain
		CreatedAt string `json:"created_at"`
	}{plain(v), wireTime(v.CreatedAt)})
}

// MarshalJSON formats Checkpoint timestamps like the response model.
func (v Checkpoint) MarshalJSON() ([]byte, error) {
	type plain Checkpoint
	return json.Marshal(struct {
		plain
		UpdatedAt string `json:"updated_at"`
	}{plain(v), wireTime(v.UpdatedAt)})
}

// MarshalJSON formats Workstream timestamps like the response model.
func (v Workstream) MarshalJSON() ([]byte, error) {
	type plain Workstream
	return json.Marshal(struct {
		plain
		CreatedAt    string  `json:"created_at"`
		UpdatedAt    string  `json:"updated_at"`
		NextReview   *string `json:"next_review_at"`
		LastProgress *string `json:"last_meaningful_progress_at"`
	}{plain(v), wireTime(v.CreatedAt), wireTime(v.UpdatedAt), optionalTime(v.NextReview), optionalTime(v.LastProgress)})
}
