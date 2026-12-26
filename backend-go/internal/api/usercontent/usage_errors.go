package usercontent

import (
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// valueError is pydantic's answer to a ValueError raised by a field or model validator.
func valueError(name, msg string, value any) *apix.Error {
	loc := []any{"body"}
	if name != "" {
		loc = append(loc, name)
	}
	return apix.Invalid(apix.Issue{Type: "value_error", Loc: loc, Input: value, Msg: "Value error, " + msg,
		Context: map[string]any{"error": map[string]any{}}})
}

// checkDevice is Field(min_length=1, max_length=200) and the blank validator; a "/" would
// address another document.
func checkDevice(device string) *apix.Error {
	loc := []any{"body", "client_device_id"}
	switch n := utf8.RuneCountInString(device); {
	case n == 0:
		return apix.Invalid(apix.Issue{Type: "string_too_short", Loc: loc, Input: device,
			Msg: "String should have at least 1 character", Context: map[string]any{"min_length": 1}})
	case n > 200:
		return apix.Invalid(apix.Issue{Type: "string_too_long", Loc: loc, Input: device,
			Msg: "String should have at most 200 characters", Context: map[string]any{"max_length": 200}})
	case strings.TrimSpace(device) == "":
		return valueError("client_device_id", "client_device_id cannot be blank", device)
	case strings.Contains(device, "/"):
		return invalidBody("client_device_id", "value_error", device)
	}
	return nil
}
