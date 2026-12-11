package users

import (
	"context"
	"errors"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type feedback struct {
	Reason  *string `json:"reason"`
	Details *string `json:"details"`
	Days    *int64  `json:"days_without_connection"`
}

func decodeFeedback(in apix.Input) (feedback, *apix.Error) {
	var value feedback
	if err := decodeBody(in, &value); err != nil {
		return value, err
	}
	for _, field := range []struct {
		name    string
		missing bool
	}{
		{"reason", value.Reason == nil}, {"details", value.Details == nil}, {"days_without_connection", value.Days == nil},
	} {
		if field.missing {
			return value, invalid("body", field.name, "missing", nil)
		}
	}
	var fields map[string]any
	if err := decodeBody(in, &fields); err != nil {
		return value, err
	}
	for key, input := range fields {
		switch key {
		case "reason", "details", "days_without_connection":
		default:
			return value, invalid("body", key, "extra_forbidden", input)
		}
	}
	switch *value.Reason {
	case "uncomfortable_to_wear", "forgot_or_no_habit", "charging_is_a_hassle", "not_useful_enough", "device_problem", "other", "note_only":
	default:
		return value, invalid("body", "reason", "literal_error", *value.Reason)
	}
	*value.Details = strings.TrimSpace(*value.Details)
	length := utf8.RuneCountInString(*value.Details)
	if length == 0 {
		return value, invalid("body", "details", "string_too_short", *value.Details)
	}
	if length > 4000 {
		return value, invalid("body", "details", "string_too_long", *value.Details)
	}
	if *value.Days < 3 {
		return value, invalid("body", "days_without_connection", "greater_than_equal", *value.Days)
	}
	if *value.Days > 100_000_000 {
		return value, invalid("body", "days_without_connection", "less_than_equal", *value.Days)
	}
	return value, nil
}

func (p Ports) submitFeedback(ctx context.Context, call apix.Call, input feedback) (struct{}, error) {
	err := p.Store.Write(ctx, call, Patch{Feedback: &Feedback{
		Reason: *input.Reason, Details: *input.Details, Days: *input.Days, Timestamp: p.Clock.Now().UTC(),
	}})
	if errors.Is(err, ErrProfileMissing) {
		err = &apix.Error{Status: 404, Reason: reasonProfileMissing, Detail: "User profile not found"}
	}
	return struct{}{}, err
}

func noContent(struct{}) apix.Output {
	return apix.Output{Status: 204, Header: map[string]string{"Content-Type": "application/json"}}
}

func (p Ports) clearPreferredApp(ctx context.Context, call apix.Call, _ struct{}) (answer, error) {
	if err := p.Store.ClearPreferredApp(ctx, call); err != nil {
		return nil, &apix.Error{Status: 500, Reason: reasonPreferenceClear, Detail: "Failed to clear app preference."}
	}
	return answer{"status": "ok", "message": "Preferred app cleared."}, nil
}
