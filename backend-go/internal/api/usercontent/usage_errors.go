package usercontent

import (
	"encoding/json"
	"strings"
	"time"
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

func usageDate(body map[string]json.RawMessage, u *Usage) (time.Time, *time.Location, *apix.Error) {
	var issues []apix.Issue
	var day time.Time
	var loc *time.Location
	var err error
	for _, f := range []struct {
		name string
		dest *string
	}{{"date", &u.Date}, {"timezone", &u.Zone}} {
		raw := body[f.name]
		v := apix.Issue{Loc: []any{"body", f.name}, Input: raw}
		switch {
		case raw == nil:
			v.Type, v.Msg, v.Input = "missing", "Field required", body
		case string(raw) == "null" || json.Unmarshal(raw, f.dest) != nil:
			v.Type, v.Msg = "string_type", "Input should be a valid string"
		default:
			msg := ""
			if f.name == "date" {
				if day, err = time.Parse(time.DateOnly, u.Date); err != nil {
					msg = "date must be a real date in YYYY-MM-DD format"
				}
			} else if loc, err = time.LoadLocation(u.Zone); err != nil || u.Zone == "" || u.Zone == "Local" {
				msg = "timezone must be a valid IANA timezone"
			}
			if msg == "" {
				continue
			}
			v.Type, v.Msg, v.Context = "value_error", "Value error, "+msg, map[string]any{"error": map[string]any{}}
		}
		issues = append(issues, v)
	}
	if len(issues) > 0 {
		return time.Time{}, nil, apix.Invalid(issues...)
	}
	return day, loc, nil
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
