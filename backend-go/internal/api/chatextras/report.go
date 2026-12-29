package chatextras

import (
	"encoding/json"
	"math"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func decodeReport(body []byte) (report, apix.Output) {
	var raw any
	if len(body) == 0 || !decode(body, &raw, false) || raw == nil {
		return report{}, fieldError("", "missing", "Field required", nil)
	}
	fields, ok := raw.(object)
	if !ok {
		return report{}, fieldError("", "model_attributes_type", "Input should be a valid dictionary or object to extract fields from", raw)
	}
	return validateFields(fields)
}

func validateFields(fields object) (report, apix.Output) {
	var issues []object
	issue := func(key, kind, msg string, value any) {
		issues = append(issues, object{"type": kind, "loc": []string{"body", key}, "msg": msg, "input": value})
	}
	text := func(key string) string {
		v, exists := fields[key]
		if !exists {
			if key == "provider" {
				issue(key, "missing", "Field required", fields)
			}
			return ""
		}
		s, valid := v.(string)
		if !valid {
			issue(key, "string_type", "Input should be a valid string", v)
		}
		return s
	}
	overflow := false
	count := func(key string) int64 {
		v, exists := fields[key]
		if !exists {
			return 0
		}
		if n, valid := v.(json.Number); valid {
			if x, ok := tokenInteger(n, &overflow); ok {
				return x
			}
		}
		issue(key, "int_type", "Input should be a valid integer", v)
		return 0
	}
	provider := text("provider")
	r := report{Provider: &provider}

	text("model")
	r.Turn = text("turn_id")
	r.Text = count("input_text_tokens")
	r.Audio = count("input_audio_tokens")
	r.Cached = count("input_cached_tokens")
	r.OutText = count("output_text_tokens")
	r.OutAudio = count("output_audio_tokens")
	text("context_plan_id")
	text("stable_cache_identity")
	text("dynamic_context_identity")
	if kind, msg := checkContextFlag(fields); kind != "" {
		issue("context_cache_replaced", kind, msg, fields["context_cache_replaced"])
	}
	if len(issues) > 0 {
		return r, detail(422, issues)
	}
	r.overflow = overflow
	return r, apix.Output{}
}

func checkContextFlag(fields object) (string, string) {
	v, exists := fields["context_cache_replaced"]
	if !exists {
		return "", ""
	}
	switch x := v.(type) {
	case bool:
		return "", ""
	case json.Number:
		n, err := x.Float64()
		if err != nil || math.Trunc(n) != n {
			return "bool_type", "Input should be a valid boolean"
		}
		if n == 0 || n == 1 {
			return "", ""
		}
	case string:
		if _, issues := apix.QueryBool(apix.Input{Query: func(string) []string { return []string{x} }}, ""); len(issues) == 0 {
			return "", ""
		}
	default:
		return "bool_type", "Input should be a valid boolean"
	}
	return "bool_parsing", "Input should be a valid boolean, unable to interpret input"
}

// Python accepts arbitrary integers. Negative counts clamp to zero and
// oversized positive values fail at persistence, after quota admission.
func tokenInteger(n json.Number, overflow *bool) (int64, bool) {
	if x, err := n.Int64(); err == nil {
		return x, true
	}
	if strings.ContainsAny(n.String(), ".eE") {
		return 0, false
	}
	if !strings.HasPrefix(n.String(), "-") {
		*overflow = true
	}
	return 0, true
}
