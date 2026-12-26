package usernotifications

import (
	"bytes"
	"encoding/json"
	"errors"
	"math"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type decoder struct {
	fields map[string]json.RawMessage
	issues []apix.Issue
}

func body(in apix.Input) (decoder, *apix.Error) {
	var d decoder
	raw := bytes.TrimSpace(in.Body)
	if len(raw) == 0 || bytes.Equal(raw, []byte("null")) {
		return d, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	if err := json.Unmarshal(raw, &d.fields); err != nil {
		if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
			return d, apix.BadJSON(syntax.Offset - 1)
		}
		return d, apix.Invalid(apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: json.RawMessage(raw)})
	}
	return d, nil
}

func (d *decoder) issue(field, kind, msg string) {
	issue := apix.Issue{Type: kind, Loc: []any{"body", field}, Msg: msg, Input: d.fields[field]}
	switch kind {
	case "missing":
		issue.Input = d.fields
	case "int_parsing":
		issue.Msg = "Input should be a valid integer, unable to parse string as an integer"
	case "bool_parsing":
		issue.Msg = "Input should be a valid boolean, unable to interpret input"
	case "value_error":
		issue.Context = map[string]any{"error": map[string]any{}}
	case "greater_than_equal":
		issue.Context = map[string]any{"ge": 1}
	case "less_than_equal":
		issue.Context = map[string]any{"le": 9007199254740991}
	}
	d.issues = append(d.issues, issue)
}

func (d *decoder) err() *apix.Error {
	if len(d.issues) == 0 {
		return nil
	}
	return apix.Invalid(d.issues...)
}

func (d *decoder) field(name string, required bool) json.RawMessage {
	raw, exists := d.fields[name]
	if !exists && required {
		d.issue(name, "missing", "Field required")
	}
	if !required && bytes.Equal(raw, []byte("null")) {
		return nil
	}
	return raw
}

func (d *decoder) string(name string, required bool) *string {
	raw := d.field(name, required)
	if raw == nil {
		return nil
	}
	var value *string
	if json.Unmarshal(raw, &value) != nil || value == nil {
		d.issue(name, "string_type", "Input should be a valid string")
		return nil
	}
	return value
}

func (d *decoder) integer(name string, required, strict bool) *int64 {
	raw := d.field(name, required)
	if raw == nil {
		return nil
	}
	value := string(raw)
	if n, err := strconv.ParseInt(value, 10, 64); err == nil {
		return &n
	}
	if !strict {
		return d.coerceInteger(name, value)
	}
	d.issue(name, "int_type", "Input should be a valid integer")
	return nil
}

func (d *decoder) coerceInteger(name, value string) *int64 {
	switch value[0] {
	case '"':
		var s string
		if err := json.Unmarshal([]byte(value), &s); err != nil {
			d.issue(name, "int_parsing", "Input should be a valid integer")
			return nil
		}
		// Pydantic accepts decimal integer strings with an optional all-zero
		// fraction. Parsing via float64 would accept exponents and round fractions.
		whole, fraction, decimal := strings.Cut(strings.TrimSpace(s), ".")
		if !decimal || (fraction != "" && strings.Trim(fraction, "0") == "") {
			if n, err := strconv.ParseInt(decimalDigits(whole), 10, 64); err == nil {
				return &n
			}
		}
		d.issue(name, "int_parsing", "Input should be a valid integer")
		return nil
	case 't':
		n := int64(1)
		return &n
	case 'f':
		n := int64(0)
		return &n
	case 'n', '[', '{':
		d.issue(name, "int_type", "Input should be a valid integer")
		return nil
	}
	if f, err := strconv.ParseFloat(value, 64); err == nil && f >= -0x1p63 && f < 0x1p63 && float64(int64(f)) == f {
		n := int64(f)
		return &n
	}
	d.issue(name, "int_from_float", "Input should be a valid integer")
	return nil
}

// Only underscores between decimal digits are separators.
func decimalDigits(s string) string {
	for i, c := range s {
		if c == '_' && (i == 0 || i+1 == len(s) || s[i-1] < '0' || s[i-1] > '9' || s[i+1] < '0' || s[i+1] > '9') {
			return ""
		}
	}
	return strings.ReplaceAll(s, "_", "")
}

func (d *decoder) boolean(name string) *bool {
	raw := d.field(name, false)
	if raw == nil {
		return nil
	}
	value := string(raw)
	if raw[0] == '"' {
		if err := json.Unmarshal(raw, &value); err != nil {
			d.issue(name, "bool_parsing", "Input should be a valid boolean")
			return nil
		}
	}
	kind := "bool_type"
	switch {
	case raw[0] == '"' || value == "true" || value == "false":
		switch strings.ToLower(value) {
		case "true", "1", "t", "yes", "y", "on":
			v := true
			return &v
		case "false", "0", "f", "no", "n", "off":
			v := false
			return &v
		}
		kind = "bool_parsing"
	case raw[0] == '-' || (raw[0] >= '0' && raw[0] <= '9'):
		if n, err := strconv.ParseFloat(value, 64); err == nil && math.Trunc(n) == n {
			if n == 0 || n == 1 {
				v := n == 1
				return &v
			}
			kind = "bool_parsing"
		}
	}
	d.issue(name, kind, "Input should be a valid boolean")
	return nil
}

func (d *decoder) zone() string {
	value := d.string("time_zone", true)
	if value == nil {
		return ""
	}
	zone := strings.TrimSpace(*value)
	if zone == "" {
		d.issue("time_zone", "value_error", "Value error, time_zone must be a non-empty IANA timezone")
	} else if !schedulable(zone) {
		d.issue("time_zone", "value_error", "Value error, time_zone must be a schedulable IANA timezone")
	}
	return zone
}

func schedulable(zone string) bool {
	for _, c := range zone {
		if c > 127 || c == '\n' || c == '\r' {
			return false
		}
	}
	name := strings.NewReplacer("_plus_", "+", "_minus_", "-").Replace(zone)
	return strings.Contains(timeZones, "\n"+strings.ToLower(name)+"\n")
}

func decodeTimeZone(in apix.Input) (string, *apix.Error) {
	d, err := body(in)
	if err != nil {
		return "", err
	}
	zone := d.zone()
	return zone, d.err()
}

func decodeRegistration(in apix.Input) (Registration, *apix.Error) {
	d, err := body(in)
	if err != nil {
		return Registration{}, err
	}
	token := d.string("fcm_token", true)
	zone := d.zone()
	order := d.integer("registration_order", false, true)
	if order != nil {
		switch {
		case *order < 1:
			d.issue("registration_order", "greater_than_equal", "Input should be greater than or equal to 1")
		case *order > 9007199254740991:
			d.issue("registration_order", "less_than_equal", "Input should be less than or equal to 9007199254740991")
		}
	}
	platform, device := in.Header("X-App-Platform"), in.Header("X-Device-Id-Hash")
	if platform == "" {
		platform = "unknown"
	}
	if device == "" {
		device = "default"
	}
	key := platform + "_" + device
	if strings.ContainsAny(key, "/") || len(key) > 1500 || (strings.HasPrefix(key, "__") && strings.HasSuffix(key, "__")) {
		d.issues = append(d.issues, apix.Issue{Type: "value_error", Loc: []any{"header", "x-device-id-hash"}, Msg: "Invalid device identifier"})
	}
	if err := d.err(); err != nil {
		return Registration{}, err
	}
	return Registration{Device: key, Token: *token, Zone: zone, Order: order}, nil
}

func decodePreferences(in apix.Input) (PreferencePatch, *apix.Error) {
	d, err := body(in)
	if err != nil {
		return PreferencePatch{}, err
	}
	patch := PreferencePatch{Enabled: d.boolean("enabled")}
	if n := d.integer("frequency", false, false); n != nil {
		switch {
		case *n < 0:
			d.issue("frequency", "greater_than_equal", "Input should be greater than or equal to 0")
		case *n > 5:
			d.issue("frequency", "less_than_equal", "Input should be less than or equal to 5")
		default:
			v := int(*n)
			patch.Frequency = &v
		}
	}
	return patch, d.err()
}

func decodeMentor(in apix.Input) (int, *apix.Error) {
	d, err := body(in)
	if err != nil {
		return 0, err
	}
	value := d.integer("frequency", true, false)
	if value == nil {
		return 0, d.err()
	}
	return int(*value), nil
}

func decodeSchedule(in apix.Input) (SchedulePatch, *apix.Error) {
	d, err := body(in)
	if err != nil {
		return SchedulePatch{}, err
	}
	patch := SchedulePatch{Enabled: d.boolean("enabled")}
	if hour := d.integer("hour", false, false); hour != nil {
		v := int(*hour)
		patch.Hour = &v
	}
	if raw := d.field("depth", false); raw != nil {
		var depth string
		switch {
		case json.Unmarshal(raw, &depth) == nil && (depth == "brief" || depth == "normal" || depth == "deep"):
			patch.Depth = &depth
		default:
			d.issue("depth", "literal_error", "Input should be 'brief', 'normal' or 'deep'")
		}
	}
	return patch, d.err()
}
