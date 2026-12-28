package speakerstail

import (
	"bytes"
	"encoding/json"
	"math"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func settingValue(raw any) (*bool, string) {
	switch x := raw.(type) {
	case nil:
		return nil, ""
	case bool:
		return &x, ""
	case string:
		switch strings.ToLower(x) {
		case "true", "1", "t", "on", "y", "yes":
			return new(true), ""
		case "false", "0", "f", "off", "n", "no":
			return new(false), ""
		}
	case json.Number:
		n, err := x.Float64()
		if err != nil {
			return nil, "bool_type"
		}
		if n == 0 || n == 1 {
			return new(n == 1), ""
		}
		if math.Trunc(n) != n {
			return nil, "bool_type"
		}
	default:
		return nil, "bool_type"
	}
	return nil, "bool_parsing"
}

func patch(in apix.Input) (Patch, *apix.Error) {
	var p Patch
	var raw any
	if len(in.Body) > 0 {
		var media string
		if in.Header != nil {
			media, _, _ = strings.Cut(in.Header("Content-Type"), ";")
		}
		main, sub, _ := strings.Cut(strings.ToLower(strings.TrimSpace(media)), "/")
		if media != "" && (main != "application" || sub != "json" && !strings.HasSuffix(sub, "+json")) {
			raw = string(in.Body)
		} else {
			in.Body = bytes.TrimPrefix(in.Body, []byte{0xef, 0xbb, 0xbf})
			d := json.NewDecoder(bytes.NewReader(in.Body))
			d.UseNumber()
			if err := d.Decode(&raw); err != nil {
				return p, apix.BadJSON(0)
			}
		}
	}
	if raw == nil {
		return p, apix.Invalid(apix.Issue{Loc: []any{"body"}, Type: "missing", Msg: "Field required"})
	}
	obj, ok := raw.(map[string]any)
	if !ok {
		return p, apix.Invalid(apix.Issue{Loc: []any{"body"}, Type: "model_attributes_type", Msg: "Input should be a valid dictionary or object to extract fields from", Input: raw})
	}
	issues := settingsFields(&p, obj)
	return p, settingsErrors(in.Body, obj, issues)
}

func settingsErrors(body []byte, obj map[string]any, issues []apix.Issue) *apix.Error {
	// Extra fields are reported in request order, after all model fields.
	if len(obj) > 0 {
		decoder := json.NewDecoder(bytes.NewReader(body))
		if _, err := decoder.Token(); err != nil {
			return apix.BadJSON(0)
		}
		for decoder.More() {
			token, err := decoder.Token()
			if err != nil {
				return apix.BadJSON(0)
			}
			var value any
			if err = decoder.Decode(&value); err != nil {
				return apix.BadJSON(0)
			}
			key, ok := token.(string)
			if !ok {
				return apix.BadJSON(0)
			}
			if v, present := obj[key]; present {
				issues = append(issues, apix.Issue{Loc: []any{"body", key}, Type: "extra_forbidden", Msg: "Extra inputs are not permitted", Input: v})
				delete(obj, key)
			}
		}
	}
	if len(issues) > 0 {
		return apix.Invalid(issues...)
	}
	return nil
}

func settingsFields(p *Patch, obj map[string]any) []apix.Issue {
	var issues []apix.Issue
	for _, name := range []string{"speaker_tag_prompts_enabled", "save_other_voice_profiles"} {
		value, kind := settingValue(obj[name])
		if kind != "" {
			msg := "Input should be a valid boolean"
			if kind == "bool_parsing" {
				msg += ", unable to interpret input"
			}
			issues = append(issues, apix.Issue{Loc: []any{"body", name}, Type: kind, Msg: msg, Input: obj[name]})
		}
		if name == "speaker_tag_prompts_enabled" {
			p.SpeakerTagPromptsEnabled = value
		} else {
			p.SaveOtherVoiceProfiles = value
		}
		delete(obj, name)
	}
	if raw := obj["source"]; raw != nil {
		source, ok := raw.(string)
		issue := apix.Issue{Loc: []any{"body", "source"}, Input: raw}
		switch {
		case !ok:
			issue.Type = "string_type"
			issue.Msg = "Input should be a valid string"
		case !oneOf(source, "settings", "first_prompt"):
			const pattern = "^(settings|first_prompt)$"
			issue.Type = "string_pattern_mismatch"
			issue.Msg = "String should match pattern '" + pattern + "'"
			issue.Context = map[string]any{"pattern": pattern}
		default:
			p.Source = &source
		}
		if issue.Type != "" {
			issues = append(issues, issue)
		}
	}
	delete(obj, "source")
	return issues
}
