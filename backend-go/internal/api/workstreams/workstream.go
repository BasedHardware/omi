package workstreams

import (
	"context"
	"encoding/json"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Workstream is the canonical client projection of a workflow thread.
type Workstream struct {
	ID           string     `json:"workstream_id" firestore:"workstream_id"`
	GoalID       *string    `json:"goal_id" firestore:"goal_id"`
	Title        string     `json:"title" firestore:"title"`
	Objective    string     `json:"objective" firestore:"objective"`
	Status       string     `json:"status" firestore:"status"`
	Summary      string     `json:"current_state_summary" firestore:"current_state_summary"`
	NextReview   *time.Time `json:"next_review_at" firestore:"next_review_at"`
	LastProgress *time.Time `json:"last_meaningful_progress_at" firestore:"last_meaningful_progress_at"`
	Sequence     int64      `json:"latest_event_sequence" firestore:"latest_event_sequence"`
	CreatedAt    time.Time  `json:"created_at" firestore:"created_at"`
	UpdatedAt    time.Time  `json:"updated_at" firestore:"updated_at"`
}

// WorkstreamPatch preserves which fields the caller supplied, including a cleared date.
type WorkstreamPatch struct {
	Mutation
	Fields     map[string]any
	HashFields map[string]any
}

// WorkstreamStore persists canonical workstream edits.
type WorkstreamStore interface {
	PatchWorkstream(context.Context, apix.Call, WorkstreamPatch) (Workstream, error)
}

// AssociationIndex refreshes the derived workstream index from current canonical state.
type AssociationIndex interface {
	Refresh(context.Context, apix.Call, string)
}

func patchRoute(store WorkstreamStore, index AssociationIndex) apix.Route {
	return apix.Route{Method: "PATCH", Pattern: "/v1/workstreams/{workstream_id}", Policy: workflowWritePolicy(), Handle: apix.Typed(decodeWorkstreamPatch,
		func(ctx context.Context, call apix.Call, in WorkstreamPatch) (Workstream, error) {
			row, err := store.PatchWorkstream(ctx, call, in)
			if err == nil && index != nil {
				index.Refresh(ctx, call, in.WorkstreamID)
			}
			return row, workflowError(err)
		}, jsonResponse[Workstream])}
}

func decodeWorkstreamPatch(in apix.Input) (WorkstreamPatch, *apix.Error) {
	mutation, refused := decodeMutation(in)
	if refused != nil {
		return WorkstreamPatch{}, refused
	}
	d, refused := requestBody(in.Body)
	if refused != nil {
		return WorkstreamPatch{}, refused
	}
	if title, present := d.payload["title"]; present {
		if title == nil {
			return WorkstreamPatch{}, apix.Invalid(apix.Issue{Type: "value_error", Loc: []any{"body"}, Input: d.payload, Msg: "Value error, title cannot be null", Context: map[string]any{"error": map[string]any{}}})
		}
		d.text("title", 1, 256, true)
		if fail := d.finish(); fail != nil {
			return WorkstreamPatch{}, fail
		}
	}
	var wire map[string]json.RawMessage
	if err := decodeWorkflowJSON(in.Body, &wire); err != nil {
		return WorkstreamPatch{}, err
	}
	if len(wire) == 0 {
		return WorkstreamPatch{}, workflowIssue("body", "workstream", nil)
	}
	patch := WorkstreamPatch{Mutation: mutation, Fields: map[string]any{}, HashFields: map[string]any{}}
	for field, raw := range wire {
		stored, canonical, ok := parsePatchField(field, raw)
		if !ok {
			return WorkstreamPatch{}, workflowIssue("body", field, nil)
		}
		patch.Fields[field] = stored
		patch.HashFields[field] = canonical
	}
	return patch, nil
}

func parsePatchField(field string, raw json.RawMessage) (stored, canonical any, valid bool) {
	if field == "next_review_at" {
		return parseReview(raw)
	}
	var text *string
	if err := json.Unmarshal(raw, &text); err != nil || text == nil {
		return nil, nil, false
	}
	switch field {
	case "title":
		valid = validLength(*text, 1, 256)
	case "objective":
		valid = validLength(*text, 1, 2048)
	case "current_state_summary":
		valid = validLength(*text, 0, 4000)
	case "status":
		valid = workstreamStatus(*text)
	}
	return *text, *text, valid
}

func parseReview(raw json.RawMessage) (any, any, bool) {
	var text *string
	if err := json.Unmarshal(raw, &text); err != nil {
		return nil, nil, false
	}
	if text == nil {
		return nil, nil, true
	}
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05"} {
		parsed, err := time.Parse(layout, *text)
		if err != nil {
			continue
		}
		parsed = parsed.Truncate(time.Microsecond)
		base := "2006-01-02T15:04:05"
		if parsed.Nanosecond() != 0 {
			base += ".000000"
		}
		if layout == time.RFC3339Nano {
			base += "Z07:00"
		}
		return parsed, parsed.Format(base), true
	}
	return nil, nil, false
}

func workstreamStatus(status string) bool {
	return slices.Contains([]string{"open", "paused", "completed", "archived"}, status)
}

// Valid reports whether a stored workstream can be returned to clients.
func (w Workstream) Valid() bool {
	return stableID(w.ID) && (w.GoalID == nil || stableID(*w.GoalID)) &&
		validLength(w.Title, 1, 256) && validLength(w.Objective, 1, 2048) && validLength(w.Summary, 0, 4000) &&
		workstreamStatus(w.Status) && w.Sequence >= 0 && !w.CreatedAt.IsZero() && !w.UpdatedAt.IsZero()
}
