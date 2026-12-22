package users

import (
	"context"
	"encoding/json"
	"maps"
	"strconv"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type assistantField struct {
	name, kind string
	limit      int
}

func assistantSections() map[string][]assistantField {
	enabled := assistantField{"enabled", "bool", 0}
	prompt := assistantField{"analysis_prompt", "string", 10000}
	notifications := assistantField{"notifications_enabled", "bool", 0}
	excluded := assistantField{"excluded_apps", "list", 0}
	extraction := assistantField{"extraction_interval", "float", 0}
	confidence := assistantField{"min_confidence", "confidence", 0}
	return map[string][]assistantField{
		"shared": {{"cooldown_interval", "int", 0}, {"glow_overlay_enabled", "bool", 0},
			{"analysis_delay", "int", 0}, {"screen_analysis_enabled", "bool", 0}},
		"focus":        {enabled, prompt, {"cooldown_interval", "int", 0}, notifications, excluded},
		"task":         {enabled, prompt, extraction, confidence, notifications, {"allowed_apps", "list", 0}, {"browser_keywords", "list", 0}},
		"advice":       {enabled, prompt, extraction, confidence, notifications, excluded},
		"memory":       {enabled, prompt, extraction, confidence, notifications, excluded},
		"floating_bar": {{"voice_answers_enabled", "bool", 0}, {"elevenlabs_voice_id", "string", 200}},
		"web_search":   {enabled},
	}
}

func decodeAssistant(in apix.Input) (map[string]any, *apix.Error) {
	var raw map[string]json.RawMessage
	if err := decodeBody(in, &raw); err != nil {
		return nil, err
	}
	patch := make(map[string]any)
	for section, fields := range assistantSections() {
		input, ok := raw[section]
		if !ok {
			continue
		}
		value, err := decodeAssistantSection(section, input, fields)
		if err != nil {
			return nil, err
		}
		patch[section] = value
	}
	if input, ok := raw["update_channel"]; ok {
		field := assistantField{"update_channel", "string", 50}
		value, err := field.decode(input, []any{"body", field.name})
		if err != nil {
			return nil, err
		}
		patch[field.name] = value
	}
	return patch, nil
}

func decodeAssistantSection(section string, raw json.RawMessage, fields []assistantField) (any, *apix.Error) {
	var object map[string]json.RawMessage
	if err := json.Unmarshal(raw, &object); err != nil {
		return nil, invalid(section, "model_attributes_type", raw)
	}
	if object == nil {
		return nil, nil
	}
	values := make(map[string]any)
	for _, field := range fields {
		input, ok := object[field.name]
		if !ok {
			continue
		}
		value, err := field.decode(input, []any{"body", section, field.name})
		if err != nil {
			return nil, err
		}
		values[field.name] = value
	}
	return values, nil
}

func (f assistantField) decode(raw json.RawMessage, loc []any) (any, *apix.Error) {
	if string(raw) == "null" {
		return nil, nil
	}
	if raw[0] == '"' && (f.kind == "bool" || f.kind == "int") {
		return f.decodeString(raw, loc)
	}
	switch f.kind {
	case "bool":
		return assistantValue[bool](raw, loc, "bool_type")
	case "int":
		return assistantValue[int64](raw, loc, "int_type")
	case "list":
		return assistantValue[[]string](raw, loc, "list_type")
	case "float", "confidence":
		value, err := assistantValue[float64](raw, loc, "float_type")
		if err == nil && f.kind == "confidence" {
			n, ok := value.(float64)
			if !ok {
				return nil, assistantInvalid(loc, raw, "float_type")
			}
			if n < 0 {
				return nil, assistantInvalid(loc, raw, "greater_than_equal")
			}
			if n > 1 {
				return nil, assistantInvalid(loc, raw, "less_than_equal")
			}
		}
		return value, err
	default:
		value, err := assistantValue[string](raw, loc, "string_type")
		if text, ok := value.(string); ok && utf8.RuneCountInString(text) > f.limit {
			return nil, apix.Invalid(apix.Issue{Loc: loc, Type: "string_too_long", Input: raw, Msg: "String should have at most " + strconv.Itoa(f.limit) + " characters"})
		}
		return value, err
	}
}

func (f assistantField) decodeString(raw json.RawMessage, loc []any) (any, *apix.Error) {
	var text string
	if err := json.Unmarshal(raw, &text); err != nil {
		return nil, apix.BadJSON(0)
	}
	in := apix.Input{Query: func(string) []string { return []string{text} }}
	var value any
	var issues []apix.Issue
	if f.kind == "bool" {
		value, issues = apix.QueryBool(in, f.name)
	} else {
		value, issues = apix.QueryInt(in, f.name)
	}
	if len(issues) > 0 {
		issues[0].Loc = loc
		return nil, apix.Invalid(issues...)
	}
	return value, nil
}

func assistantValue[T any](raw json.RawMessage, loc []any, kind string) (any, *apix.Error) {
	var value T
	if err := json.Unmarshal(raw, &value); err != nil {
		return nil, assistantInvalid(loc, raw, kind)
	}
	return value, nil
}

func assistantInvalid(loc []any, raw json.RawMessage, kind string) *apix.Error {
	msg := map[string]string{
		"float_type": "Input should be a valid number", "int_type": "Input should be a valid integer",
		"string_type": "Input should be a valid string", "bool_type": "Input should be a valid boolean",
		"list_type": "Input should be a valid list", "greater_than_equal": "Input should be greater than or equal to 0",
		"less_than_equal": "Input should be less than or equal to 1",
	}[kind]
	return apix.Invalid(apix.Issue{Loc: loc, Type: kind, Msg: msg, Input: raw})
}

func assistantAnswer(stored map[string]any) answer {
	result := make(answer, len(stored)+8)
	maps.Copy(result, stored)
	for section, fields := range assistantSections() {
		values, ok := stored[section].(map[string]any)
		if !ok || values == nil {
			result[section] = nil
			continue
		}
		projected := make(map[string]any, len(fields))
		for _, field := range fields {
			projected[field.name] = values[field.name]
		}
		result[section] = projected
	}
	result["update_channel"] = stored["update_channel"]
	return result
}

func (p Ports) getAssistant(ctx context.Context, call apix.Call, _ struct{}) (answer, error) {
	stored, err := p.Store.Assistant(ctx, call, nil)
	return assistantAnswer(stored), err
}

func (p Ports) setAssistant(ctx context.Context, call apix.Call, patch map[string]any) (answer, error) {
	stored, err := p.Store.Assistant(ctx, call, patch)
	return assistantAnswer(stored), err
}
