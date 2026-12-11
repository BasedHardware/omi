// Package users translates settings between the client wire format and Go domain types.
package users

import (
	"context"
	"encoding/json"
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/users/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type answer map[string]any

func output(a answer) apix.Output                { return apix.Output{Body: a} }
func nothing(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

func decodeBody[T any](in apix.Input, dst *T) *apix.Error {
	if len(in.Body) == 0 || string(in.Body) == "null" {
		return invalid("body", "", "missing", nil)
	}
	var err = json.Unmarshal(in.Body, dst)
	if err == nil {
		return nil
	}
	if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
		return apix.BadJSON(syntax.Offset - 1)
	}
	if wrong, ok := errors.AsType[*json.UnmarshalTypeError](err); ok {
		return invalid("body", wrong.Field, wrong.Type.Kind().String()+"_type", wrong.Value)
	}
	return invalid("body", "", "model_attributes_type", nil)
}

func invalid(source, field, kind string, input any) *apix.Error {
	loc := []any{source}
	if field != "" {
		loc = append(loc, field)
	}
	return apix.Invalid(apix.Issue{Loc: loc, Type: kind, Msg: kind, Input: input})
}

func decodeLanguage(in apix.Input) (Patch, *apix.Error) {
	var body struct {
		Language *string `json:"language"`
	}
	if err := decodeBody(in, &body); err != nil {
		return Patch{}, err
	}
	if body.Language == nil {
		return Patch{}, invalid("body", "language", "missing", map[string]any{})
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

func decodeOnboarding(in apix.Input) (Patch, *apix.Error) {
	var body struct {
		Completed       *bool   `json:"completed"`
		DeviceCompleted *bool   `json:"device_onboarding_completed"`
		Source          *string `json:"acquisition_source"`
	}
	if err := decodeBody(in, &body); err != nil {
		return Patch{}, err
	}
	return Patch{Onboarding: &Onboarding{Completed: body.Completed, DeviceCompleted: body.DeviceCompleted, Source: body.Source}}, nil
}

func decodeRecording(in apix.Input) (Patch, *apix.Error) {
	values := in.Query("value")
	if len(values) == 0 {
		return Patch{}, invalid("query", "value", "missing", nil)
	}
	var value bool
	raw := values[len(values)-1]
	switch strings.ToLower(raw) {
	case "1", "true", "t", "yes", "y", "on":
		value = true
	case "0", "false", "f", "no", "n", "off":
	default:
		return Patch{}, invalid("query", "value", "bool_parsing", raw)
	}
	return Patch{Recording: &value}, nil
}

func decodeConsent(in apix.Input) (bool, *apix.Error) {
	var body struct {
		Enabled    *bool `json:"enabled"`
		Disclosure bool  `json:"disclosure_accepted"`
	}
	if err := decodeBody(in, &body); err != nil {
		return false, err
	}
	if body.Enabled == nil {
		return false, invalid("body", "enabled", "missing", map[string]any{})
	}
	if *body.Enabled && !body.Disclosure {
		return false, &apix.Error{Status: 422, Reason: reasonDisclosure, Detail: "location context requires accepting the provider disclosure"}
	}
	return *body.Enabled, nil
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
	return answer{"opted_in": s.TrainingStatus != nil, "status": s.TrainingStatus}, nil
}
