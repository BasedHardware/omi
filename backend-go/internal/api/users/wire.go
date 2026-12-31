// Package users translates settings between the client wire format and Go domain types.
package users

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"math"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/users/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type answer map[string]any

func output(a answer) apix.Output                { return apix.Output{Body: a} }
func nothing(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

func decodeBody[T any](in apix.Input, dst *T) *apix.Error {
	if len(in.Body) == 0 || string(in.Body) == "null" {
		return invalid("", "missing", nil)
	}
	var err = json.Unmarshal(in.Body, dst)
	if err == nil {
		return nil
	}
	if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
		return apix.BadJSON(syntax.Offset - 1)
	}
	if wrong, ok := errors.AsType[*json.UnmarshalTypeError](err); ok {
		return invalid(wrong.Field, wrong.Type.Kind().String()+"_type", wrong.Value)
	}
	return invalid("", "model_attributes_type", nil)
}

func invalid(field, kind string, input any) *apix.Error {
	loc := []any{"body"}
	if field != "" {
		loc = append(loc, field)
	}
	msg := map[string]string{
		"missing": "Field required", "string_type": "Input should be a valid string", "bool_type": "Input should be a valid boolean",
		"int64_type": "Input should be a valid integer", "float64_type": "Input should be a valid number", "slice_type": "Input should be a valid list",
		"model_attributes_type": "Input should be a valid dictionary or object to extract fields from",
		"extra_forbidden":       "Extra inputs are not permitted", "string_too_short": "String should have at least 1 character",
		"string_too_long": "String should have at most 4000 characters", "greater_than_equal": "Input should be greater than or equal to 3",
		"less_than_equal": "Input should be less than or equal to 100000000",
		"literal_error":   "Input should be 'uncomfortable_to_wear', 'forgot_or_no_habit', 'charging_is_a_hassle', 'not_useful_enough', 'device_problem', 'other' or 'note_only'",
	}[kind]
	if field == "accuracy" && kind == "greater_than_equal" {
		msg = "Input should be greater than or equal to 0"
	}
	if field == "capture_source" && kind == "literal_error" {
		msg = "Input should be 'current_position', 'last_known_position', 'manual' or 'integration'"
	}
	switch kind {
	case "int64_type":
		kind = "int_type"
	case "float64_type":
		kind = "float_type"
	case "slice_type":
		kind = "list_type"
	}
	return apix.Invalid(apix.Issue{Loc: loc, Type: kind, Msg: msg, Input: input})
}

func decodeLanguage(in apix.Input) (Patch, *apix.Error) {
	var body struct {
		Language *string `json:"language"`
	}
	if err := decodeBody(in, &body); err != nil {
		return Patch{}, err
	}
	if body.Language == nil {
		return Patch{}, invalid("language", "missing", map[string]any{})
	}
	code, single := rules.Language(*body.Language)
	if code == "" {
		return Patch{}, &apix.Error{Status: 400, Reason: reasonLanguage, Detail: "A supported language code is required"}
	}
	return Patch{Language: code, Single: &single}, nil
}

func decodePreferences(in apix.Input) (Patch, *apix.Error) {
	var body struct {
		Single     *bool     `json:"single_language_mode"`
		Vocabulary *[]string `json:"vocabulary"`
	}
	if err := decodeBody(in, &body); err != nil {
		return Patch{}, err
	}
	if body.Vocabulary != nil && len(*body.Vocabulary) > 100 {
		return Patch{}, &apix.Error{Status: 400, Reason: reasonVocabulary, Detail: "Custom vocabulary is limited to 100 terms"}
	}
	return Patch{Single: body.Single, Vocabulary: body.Vocabulary}, nil
}

// decodeOnboarding is OnboardingStateUpdate: pydantic's lax bool and strict str, every
// field's error in field order.
func decodeOnboarding(in apix.Input) (Patch, *apix.Error) {
	var body struct {
		Completed       json.RawMessage `json:"completed"`
		Source          json.RawMessage `json:"acquisition_source"`
		DeviceCompleted json.RawMessage `json:"device_onboarding_completed"`
	}
	if err := decodeBody(in, &body); err != nil {
		return Patch{}, err
	}
	var issues []apix.Issue
	completed := laxBool("completed", body.Completed, &issues)
	source := optString("acquisition_source", body.Source, &issues)
	device := laxBool("device_onboarding_completed", body.DeviceCompleted, &issues)
	if len(issues) > 0 {
		return Patch{}, apix.Invalid(issues...)
	}
	return Patch{Onboarding: &Onboarding{Completed: completed, DeviceCompleted: device, Source: source}}, nil
}

// laxBool is pydantic's lax bool: true and false, the strings it names, and the numbers 0
// and 1. A whole number or an unknown string is bool_parsing; anything else is bool_type.
func laxBool(name string, raw json.RawMessage, issues *[]apix.Issue) *bool {
	value, ok := rawValue(raw)
	if !ok {
		return nil
	}
	yes, no := true, false
	kind := "bool_type"
	switch v := value.(type) {
	case bool:
		return &v
	case string:
		switch strings.ToLower(v) {
		case "1", "on", "t", "true", "y", "yes":
			return &yes
		case "0", "off", "f", "false", "n", "no":
			return &no
		}
		kind = "bool_parsing"
	case json.Number:
		var whole bool
		switch f, err := v.Float64(); {
		case err == nil && f == 0:
			return &no
		case err == nil && f == 1:
			return &yes
		case strings.ContainsAny(v.String(), ".eE"):
			whole = err == nil && f == math.Trunc(f)
		default:
			_, err = strconv.ParseInt(v.String(), 10, 64)
			whole = err == nil
		}
		if whole {
			kind = "bool_parsing"
		}
	}
	msg := "Input should be a valid boolean"
	if kind == "bool_parsing" {
		msg += ", unable to interpret input"
	}
	*issues = append(*issues, apix.Issue{Type: kind, Loc: []any{"body", name}, Msg: msg, Input: echo(raw, value)})
	return nil
}

// optString is Optional[str]: a JSON string or null.
func optString(name string, raw json.RawMessage, issues *[]apix.Issue) *string {
	value, ok := rawValue(raw)
	if !ok {
		return nil
	}
	if v, isString := value.(string); isString {
		return &v
	}
	*issues = append(*issues, apix.Issue{Type: "string_type", Loc: []any{"body", name}, Msg: "Input should be a valid string", Input: echo(raw, value)})
	return nil
}

// rawValue decodes one field; absent and null are both None.
func rawValue(raw json.RawMessage) (any, bool) {
	if len(raw) == 0 || string(raw) == "null" {
		return nil, false
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	var value any
	if decoder.Decode(&value) != nil {
		return nil, false
	}
	return value, true
}

// echo is the input as FastAPI sends it back: floats keep their ".0", containers their order.
func echo(raw json.RawMessage, value any) any {
	switch v := value.(type) {
	case json.Number:
		if f, err := v.Float64(); err == nil && strings.ContainsAny(v.String(), ".eE") {
			return apix.Float(f)
		}
		return v
	case string, bool:
		return v
	}
	return raw
}

func decodeRecording(in apix.Input) (Patch, *apix.Error) {
	value, issues := apix.QueryBool(in, "value")
	if issues != nil {
		return Patch{}, apix.Invalid(issues...)
	}
	return Patch{Recording: &value}, nil
}

func decodeConsent(in apix.Input) (bool, *apix.Error) {
	var body map[string]json.RawMessage
	if err := decodeBody(in, &body); err != nil {
		return false, err
	}
	var issues []apix.Issue
	flag := func(name string, required bool) bool {
		raw, present := body[name]
		if !present {
			if required {
				issues = append(issues, apix.Issue{Type: "missing", Loc: []any{"body", name}, Msg: "Field required", Input: body})
			}
			return false
		}
		if string(raw) == "null" {
			issues = append(issues, apix.Issue{Type: "bool_type", Loc: []any{"body", name}, Msg: "Input should be a valid boolean"})
			return false
		}
		value := laxBool(name, raw, &issues)
		return value != nil && *value
	}
	enabled := flag("enabled", true)
	accepted := flag("disclosure_accepted", false)
	if len(issues) != 0 {
		return false, apix.Invalid(issues...)
	}
	if enabled && !accepted {
		return false, &apix.Error{Status: 422, Reason: reasonDisclosure, Detail: "location context requires accepting the provider disclosure"}
	}
	return enabled, nil
}

func (p Ports) profile(ctx context.Context, call apix.Call, _ struct{}) (answer, error) {
	v, err := p.Store.ReadProfile(ctx, call)
	if errors.Is(err, ErrProfileMissing) {
		return nil, &apix.Error{Status: 410, Reason: reasonProfileMissing, Detail: "User not found"}
	}
	if err != nil {
		return nil, err
	}
	uid := call.Tenant()
	if v.UID != nil {
		uid = *v.UID
	}
	result := answer{
		"uid": uid, "email": v.Email, "name": v.Name, "time_zone": v.TimeZone, "created_at": v.CreatedAt,
		"motivation": v.Motivation, "use_case": v.UseCase, "job": v.Job, "company": v.Company,
		"data_protection_level": v.DataProtectionLevel, "migration_status": v.MigrationStatus,
	}
	if v.Language != nil {
		result["language"] = *v.Language
	}
	if v.StoreRecordingPermission != nil {
		result["store_recording_permission"] = *v.StoreRecordingPermission
	}
	if v.Onboarding != nil {
		result["onboarding"] = v.Onboarding
	}
	return result, nil
}

func language(s Settings, _ string) (answer, error) {
	var value any
	if s.Language != "" {
		value = s.Language
	}
	return answer{"language": value}, nil
}

func preferences(s Settings, _ string) (answer, error) {
	return answer{"language": s.Language, "single_language_mode": s.Preferences.Single,
		"uses_custom_stt": s.Preferences.UsesCustomSTT, "custom_stt_since": s.Preferences.CustomSTTSince,
		"vocabulary": append([]string{}, s.Preferences.Vocabulary...)}, nil
}

func recording(s Settings, _ string) (answer, error) {
	return answer{"store_recording_permission": s.Recording != nil && *s.Recording}, nil
}

func privateSync(s Settings, _ string) (answer, error) {
	return answer{"private_cloud_sync_enabled": s.PrivateSync == nil || *s.PrivateSync}, nil
}

func training(s Settings, _ string) (answer, error) {
	return answer{"opted_in": s.TrainingOptedIn, "status": s.TrainingStatus}, nil
}
