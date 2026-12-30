package usercontent

import (
	"encoding/json"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func personName(in apix.Input) (string, *apix.Error) {
	if len(in.Body) == 0 {
		return "", invalidBody("", "missing", nil)
	}
	var input any
	if err := json.Unmarshal(in.Body, &input); err != nil {
		_, e := bodyObject(in)
		return "", e
	}
	if input == nil {
		return "", invalidBody("", "missing", nil)
	}
	body, ok := input.(map[string]any)
	if !ok {
		return "", apix.Invalid(apix.Issue{Loc: []any{"body"}, Type: "model_attributes_type", Msg: "Input should be a valid dictionary or object to extract fields from", Input: input})
	}
	raw, present := body["name"]
	if !present {
		return "", invalidBody("name", "missing", body)
	}
	issue := apix.Issue{Loc: []any{"body", "name"}, Input: raw}
	name, ok := raw.(string)
	if !ok {
		issue.Type, issue.Msg = "string_type", "Input should be a valid string"
		return "", apix.Invalid(issue)
	}
	switch n := utf8.RuneCountInString(name); {
	case n < 2:
		issue.Type, issue.Msg, issue.Context = "string_too_short", "String should have at least 2 characters", map[string]any{"min_length": 2}
	case n > 40:
		issue.Type, issue.Msg, issue.Context = "string_too_long", "String should have at most 40 characters", map[string]any{"max_length": 40}
	default:
		return name, nil
	}
	return "", apix.Invalid(issue)
}
