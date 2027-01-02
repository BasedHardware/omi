package chatextras

import (
	"encoding/json"
	"errors"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Pydantic coerces ordinary bool and integer fields. Realtime token counts
// deliberately use plain int64 instead, to keep the StrictInt boundary.
type flag bool

func (v *flag) UnmarshalJSON(raw []byte) error {
	switch strings.ToLower(scalar(raw)) {
	case "true", "t", "yes", "y", "1", "on":
		*v = true
	case "false", "f", "no", "n", "0", "off":
		*v = false
	default:
		return errors.New("invalid boolean")
	}
	return nil
}

type integer int64

func (v *integer) UnmarshalJSON(raw []byte) error {
	s := strings.TrimSpace(scalar(raw))
	switch string(raw) {
	case "true":
		s = "1"
	case "false":
		s = "0"
	}
	whole, frac, dot := strings.Cut(s, ".")
	if dot && (frac == "" || strings.Trim(frac, "0") != "") {
		return errors.New("expected integer")
	}
	n, err := strconv.ParseInt(whole, 10, 64)
	if err != nil {
		return err
	}
	*v = integer(n)
	return nil
}

func scalar(raw []byte) string {
	if len(raw) > 0 && raw[0] == '"' {
		var s string
		if json.Unmarshal(raw, &s) == nil {
			return s
		}
	}
	return string(raw)
}

func validation(body []byte, required ...string) apix.Output {
	var data object
	if len(body) == 0 || hasNullBody(body) {
		return fieldError("", "missing", "Field required", nil)
	}
	if !decode(body, &data, false) {
		return invalid("")
	}
	var missing []object
	for _, key := range required {
		if _, ok := data[key]; !ok {
			missing = append(missing, object{"loc": []string{"body", key}, "type": "missing", "msg": "Field required", "input": data})
		}
	}
	if len(missing) > 0 {
		return detail(422, missing)
	}
	return invalid("")
}

func fieldError(field, kind, message string, input any) apix.Output {
	loc := []string{"body"}
	if field != "" {
		loc = append(loc, field)
	}
	return detail(422, []object{{"loc": loc, "type": kind, "msg": message, "input": input}})
}

func realtimeInvalid(body []byte) apix.Output {
	var data object
	if !decode(body, &data, false) {
		return validation(body, "provider")
	}
	if _, ok := data["provider"]; !ok {
		return validation(body, "provider")
	}
	for _, key := range []string{"provider", "model", "turn_id", "context_plan_id", "stable_cache_identity", "dynamic_context_identity"} {
		if v, exists := data[key]; exists {
			if _, ok := v.(string); !ok {
				return fieldError(key, "string_type", "Input should be a valid string", v)
			}
		}
	}
	for _, key := range []string{"input_text_tokens", "input_audio_tokens", "input_cached_tokens", "output_text_tokens", "output_audio_tokens"} {
		if v, exists := data[key]; exists {
			n, ok := v.(json.Number)
			if !ok {
				return fieldError(key, "int_type", "Input should be a valid integer", v)
			}
			if _, err := n.Int64(); err != nil {
				return fieldError(key, "int_type", "Input should be a valid integer", v)
			}
		}
	}
	return invalid("")
}
