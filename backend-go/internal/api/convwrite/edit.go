package convwrite

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Edit is one validated change. Only a visibility change updates sharing hints.
type Edit struct {
	Changes    *Changes
	ID         string
	Visibility string
	Starred    bool
	Title      *string
	Summary    *string
	AppID      *string
}

// The conversation guard distinguishes paid access from a dependency failure.
var (
	ErrAppMissing   = errors.New("missing app summary")
	ErrAppAmbiguous = errors.New("ambiguous app summary")
	ErrJob          = errors.New("job not found")
	ErrDescription  = errors.New("description not found")
	ErrMissing      = errors.New("conversation not found")
	ErrLocked       = errors.New("conversation locked")
	ErrRecovery     = errors.New("access recovery unavailable")
	ErrMarkers      = errors.New("conversation markers unavailable")
)

func decodeEdit(in apix.Input, action string) (Edit, *apix.Error) {
	e := Edit{ID: in.Path("conversation_id")}
	var issues []apix.Issue
	switch action {
	case "events", taskItems, removeItem, renameItem:
		return decodeChanges(e, action, in.Body)
	case "summary":
		return decodeSummary(e, in.Body)
	case "title":
		title, bad := apix.QueryString(in, "title")
		e.Title, issues = &title, bad
	case "visibility":
		e.Visibility, issues = apix.QueryString(in, "value")
		const choices = "'private', 'shared' or 'public'"
		if issues == nil && e.Visibility != "private" && e.Visibility != "shared" && e.Visibility != "public" {
			issues = []apix.Issue{{Type: "enum", Loc: []any{"query", "value"}, Msg: "Input should be " + choices, Input: e.Visibility, Context: map[string]any{"expected": choices}}}
		}
	case "starred":
		e.Starred, issues = apix.QueryBool(in, "starred")
	}
	if len(issues) > 0 {
		return Edit{}, apix.Invalid(issues...)
	}
	return e, nil
}

func edit(r Writer, action string) apix.HandlerFunc {
	return apix.Typed(func(in apix.Input) (Edit, *apix.Error) { return decodeEdit(in, action) },
		func(ctx context.Context, c apix.Call, e Edit) (json.RawMessage, error) {
			row, err := r.Edit(ctx, c, e)
			if errors.Is(err, ErrDescription) {
				return nil, &apix.Error{Reason: "conversation_edit", Status: 404, Detail: "Action item with description '" + e.Changes.Old + "' not found"}
			}
			if err != nil {
				return nil, editError(err)
			}
			return row, nil
		}, func(row json.RawMessage) apix.Output {
			body := map[string]any{"status": "Ok"}
			if row != nil {
				body["conversation"] = row
			}
			return apix.Output{Body: body}
		})
}

func editError(err error) *apix.Error {
	const reason = "conversation_edit"
	switch {
	case errors.Is(err, ErrAppMissing):
		return &apix.Error{Reason: reason, Status: 404, Detail: "App summary not found for this conversation"}
	case errors.Is(err, ErrAppAmbiguous):
		return &apix.Error{Reason: reason, Status: 409, Detail: "Multiple summaries share this app ID; edit cannot be targeted safely"}
	case errors.Is(err, ErrJob):
		return &apix.Error{Reason: reason, Status: 404, Detail: "Conversation finalization job not found"}
	case errors.Is(err, ErrMissing):
		return &apix.Error{Reason: reason, Status: 404, Detail: "Conversation not found"}
	case errors.Is(err, ErrLocked):
		return &apix.Error{Reason: reason, Status: 402, Detail: "A paid plan is required to access this conversation."}
	case errors.Is(err, ErrRecovery):
		return &apix.Error{Reason: reason, Status: 503, Detail: "Saved conversation access could not be restored. Please retry."}
	case errors.Is(err, ErrMarkers):
		return &apix.Error{Reason: reason, Status: 503, Detail: map[string]string{"code": "conversation_processing_retryable", "message": "Conversation processing is temporarily unavailable. Please retry."}, Header: map[string]string{"Retry-After": "2"}}
	default:
		return &apix.Error{Reason: reason, Status: 500, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
	}
}

func decodeSummary(e Edit, body []byte) (Edit, *apix.Error) {
	var v any
	if len(body) > 0 && json.Unmarshal(bytes.TrimPrefix(body, []byte{0xef, 0xbb, 0xbf}), &v) != nil {
		v = string(body)
	}
	if v == nil {
		return e, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	var issues bodyIssues
	m := issues.object(v)
	if m != nil {
		if m["app_id"] != nil {
			issues.text(m, "app_id", 0)
			if app, ok := m["app_id"].(string); ok {
				e.AppID = &app
			}
		}
		issues.text(m, "content", 10000)
		if content, ok := m["content"].(string); ok {
			e.Summary = &content
		}
	}
	if len(issues) != 0 {
		return e, apix.Invalid(issues...)
	}
	return e, nil
}
