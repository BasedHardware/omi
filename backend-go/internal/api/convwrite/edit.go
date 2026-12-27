package convwrite

import (
	"context"
	"encoding/json"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Edit holds validated inputs and the app version used by free history.
type Edit struct {
	Title                             *string
	ID, Platform, Version, Visibility string
	Starred                           *bool
	Unlink                            bool
}

// Guard failures preserve distinct Python responses.
var (
	ErrMissing  = errors.New("conversation not found")
	ErrLocked   = errors.New("conversation locked")
	ErrHistory  = errors.New("hidden history")
	ErrRecovery = errors.New("access recovery unavailable")
	ErrMarkers  = errors.New("conversation markers unavailable")
)

func decodeEdit(in apix.Input, action string) (Edit, *apix.Error) {
	e := Edit{ID: in.Path("conversation_id"), Platform: in.Header("X-App-Platform"), Version: in.Header("X-App-Version"), Unlink: action == "calendar-event"}
	var issues []apix.Issue
	switch action {
	case "title":
		value, bad := apix.QueryString(in, "title")
		e.Title, issues = &value, bad
	case "visibility":
		e.Visibility, issues = apix.QueryString(in, "value")
		const choices = "'private', 'shared' or 'public'"
		if issues == nil && e.Visibility != "private" && e.Visibility != "shared" && e.Visibility != "public" {
			issues = []apix.Issue{{Type: "enum", Loc: []any{"query", "value"}, Msg: "Input should be " + choices, Input: e.Visibility, Context: map[string]any{"expected": choices}}}
		}
	case "starred":
		var starred bool
		starred, issues = apix.QueryBool(in, "starred")
		e.Starred = &starred
	}
	if len(issues) > 0 {
		return Edit{}, apix.Invalid(issues...)
	}
	return e, nil
}

func edit(r Reader, action string) apix.HandlerFunc {
	return apix.Typed(func(in apix.Input) (Edit, *apix.Error) { return decodeEdit(in, action) },
		func(ctx context.Context, c apix.Call, e Edit) (json.RawMessage, error) {
			row, err := r.Edit(ctx, c, e)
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
	case errors.Is(err, ErrHistory):
		return &apix.Error{Reason: reason, Status: 402, Detail: "A paid plan is required to access this conversation.", Header: map[string]string{"X-Omi-Lock-Reason": "history"}}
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
