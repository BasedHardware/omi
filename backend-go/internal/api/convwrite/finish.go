package convwrite

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Admission owns the transaction and the subsequent Cloud Tasks handoff.
type Admission interface {
	Finalize(context.Context, apix.Call, Finish) (json.RawMessage, error)
}

// Finish carries only fields used by the durable finalizer.
type Finish struct {
	ID                   string
	Calendar, Projection map[string]any
}

// Admission refusals leave the recording in progress.
var (
	ErrDispatch = errors.New("dispatch unavailable")
	ErrKeys     = errors.New("live session required")
)

func finishRoute(a Admission, p apix.Policy) apix.Route {
	p.JSONBody, p.MaxBodyBytes = true, 16<<20
	p.RateLimit = apix.RateLimit{Name: "conversations:create", Subject: apix.SubjectUID, Max: 10, Window: time.Hour, Outage: apix.OutageAllow}
	h := apix.Typed(decodeFinish, func(ctx context.Context, c apix.Call, f Finish) (json.RawMessage, error) {
		row, err := a.Finalize(ctx, c, f)
		switch {
		case errors.Is(err, ErrDispatch):
			return nil, &apix.Error{Status: 503, Reason: "conversation_edit", Detail: "Conversation finalization is temporarily unavailable"}
		case errors.Is(err, ErrKeys):
			return nil, &apix.Error{Status: 409, Reason: "conversation_edit", Detail: "BYOK finalization is not supported on this route; use the live listen session"}
		case err != nil:
			return nil, editError(err)
		}
		return row, nil
	}, func(row json.RawMessage) apix.Output {
		return apix.Output{Body: map[string]any{"conversation": row, "messages": []any{}}}
	})
	return apix.Route{Method: "POST", Pattern: "/v1/conversations/{conversation_id}/finalize", Policy: p, Handle: h}
}

func decodeFinish(in apix.Input) (Finish, *apix.Error) {
	f := Finish{ID: in.Path("conversation_id")}
	var raw any
	if len(in.Body) > 0 && json.Unmarshal(in.Body, &raw) != nil {
		raw = string(in.Body)
	}
	if raw == nil {
		return f, nil
	}
	var issues bodyIssues
	m := issues.object(raw)
	const key = "calendar_meeting_context"
	if m[key] != nil {
		var sub bodyIssues
		if cal := sub.object(m[key]); cal != nil {
			f.Calendar = sub.meeting(cal)
		}
		for _, i := range sub {
			i.Loc = append([]any{"body", key}, i.Loc[1:]...)
			issues = append(issues, i)
		}
	}
	if m["live_conversation_id"] != nil {
		issues.text(m, "live_conversation_id", 0)
	}
	if m["client_processing"] != nil {
		var payload struct {
			Projection map[string]any `json:"client_processing"`
		}
		dec := json.NewDecoder(bytes.NewReader(in.Body))
		dec.UseNumber()
		if dec.Decode(&payload) == nil {
			f.Projection = ProjectionFields(payload.Projection)
		}
	}
	if len(issues) > 0 {
		return f, apix.Invalid(issues...)
	}
	return f, nil
}

func (s *bodyIssues) meeting(m map[string]any) map[string]any {
	out := map[string]any{"participant_sources": nil}
	for _, key := range []string{"calendar_event_id", "title"} {
		s.text(m, key, 0)
		out[key] = m[key]
	}
	out["participants"] = s.participants(m)
	return s.calendarFields(m, out)
}

func (s *bodyIssues) participants(m map[string]any) []any {
	participants := []any{}
	if v, ok := m["participants"]; ok {
		for idx, raw := range s.list(v, 1<<24, "participants") {
			person := s.object(raw, "participants", idx)
			for _, key := range []string{"name", "email"} {
				if person[key] != nil {
					s.text(person, key, 0, "participants", idx)
				}
			}
			participants = append(participants, map[string]any{"name": person["name"], "email": person["email"]})
		}
	}
	return participants
}

func (s *bodyIssues) calendarFields(m, out map[string]any) map[string]any {
	for _, key := range []string{"platform", "meeting_link", "start_time", "duration_minutes", "notes", "calendar_source"} {
		v, present := m[key]
		switch key {
		case "start_time":
			v = s.timestamp(m, key)
		case "duration_minutes":
			if !present {
				s.add("missing", "Field required", m, nil, key)
			} else {
				v = s.index(v, key)
			}
		default:
			if v != nil {
				s.text(m, key, 0)
			} else if key == "calendar_source" && !present {
				v = "system_calendar"
			}
		}
		out[key] = v
	}
	return out
}

// ProjectionFields preserves strict integer validation and Firestore integer fields.
func ProjectionFields(m map[string]any) map[string]any {
	for k, v := range m {
		switch x := v.(type) {
		case json.Number:
			if n, err := x.Int64(); err == nil {
				m[k] = n
			} else {
				if f, e := x.Float64(); e == nil {
					m[k] = f
				} else {
					m[k] = nil
				}
			}
		case map[string]any:
			ProjectionFields(x)
		case []any:
			for _, item := range x {
				if obj, ok := item.(map[string]any); ok {
					ProjectionFields(obj)
				}
			}
		}
	}
	return m
}
