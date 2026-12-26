package rules

import (
	"encoding/json"
	"sort"
	"strconv"
	"strings"
	"time"
)

// ContractError is a batch or query outcome the handler maps to HTTP: the Go form of
// TelemetryContractError (backend/config/client_telemetry.py). RetryAfter is zero when the
// response carries no Retry-After header.
type ContractError struct {
	Status     int
	Code       string
	Message    string
	RetryAfter int
}

func (e *ContractError) Error() string { return e.Code }

func invalid(message string) *ContractError {
	return &ContractError{Status: 422, Code: "telemetry_invalid", Message: message}
}

// object returns the value as a JSON object, or the Python message for a non-object.
func object(value any, label string) (map[string]any, *ContractError) {
	out, ok := value.(map[string]any)
	if !ok {
		return nil, invalid(label + " must be an object")
	}
	return out, nil
}

// rejectUnknown is _reject_unknown: the first failure names every extra key, sorted.
func rejectUnknown(payload map[string]any, allowed func(string) bool, label string) *ContractError {
	var extra []string
	for key := range payload {
		if !allowed(key) {
			extra = append(extra, key)
		}
	}
	if len(extra) == 0 {
		return nil
	}
	sort.Strings(extra)
	return invalid(label + " contains unknown keys: " + strings.Join(extra, ", "))
}

func enum(value any, allowed func(string) bool, label string) (string, *ContractError) {
	text, ok := value.(string)
	if !ok || !allowed(text) {
		return "", invalid(label + " is not an allowed value")
	}
	return text, nil
}

// bucket folds a descriptive value into its closed set: an alias is resolved, anything
// outside the set (or not a string) becomes "unknown". It never fails.
func bucket(value any, allowed func(string) bool, alias func(string) string) string {
	text, ok := value.(string)
	if !ok {
		return "unknown"
	}
	if alias != nil {
		text = alias(text)
	}
	if allowed(text) {
		return text
	}
	return "unknown"
}

func boolean(value any, label string) (bool, *ContractError) {
	out, ok := value.(bool)
	if !ok {
		return false, invalid(label + " must be a boolean")
	}
	return out, nil
}

// integer is _int: a JSON integer literal within [low, high]. A float literal, a bool and a
// string are "must be an integer"; an integer too large for int64 is "out of range", as any
// value beyond the bounds is.
func integer(value any, label string, low, high int64) (int64, *ContractError) {
	number, ok := value.(json.Number)
	if !ok || !IsIntegerLiteral(number) {
		return 0, invalid(label + " must be an integer")
	}
	parsed, err := strconv.ParseInt(number.String(), 10, 64)
	if err != nil || parsed < low || parsed > high {
		return 0, invalid(label + " is out of range")
	}
	return parsed, nil
}

// as returns value as a T, or T's zero value when it is not one.
func as[T any](value any) T {
	out, ok := value.(T)
	if !ok {
		var zero T
		return zero
	}
	return out
}

// IsoZ renders an instant the way iso_z does: UTC, microseconds only when non-zero, "Z".
func IsoZ(at time.Time) string {
	utc := at.UTC()
	text := utc.Format("2006-01-02T15:04:05")
	if micro := utc.Nanosecond() / 1000; micro != 0 {
		text += "." + leftPad(strconv.Itoa(micro), 6)
	}
	return text + "Z"
}

func leftPad(text string, width int) string {
	for len(text) < width {
		text = "0" + text
	}
	return text
}

// DayOf is the UTC calendar day of an instant, YYYY-MM-DD.
func DayOf(at time.Time) string {
	return at.UTC().Format("2006-01-02")
}

// timestamp is _timestamp: an offset-carrying ISO instant no more than five minutes ahead
// of now and no more than 24 hours old.
func timestamp(value any, now time.Time) (time.Time, *ContractError) {
	text, ok := value.(string)
	if !ok {
		return time.Time{}, invalid("occurred_at must be a UTC timestamp")
	}
	parsed, aware, ok := ParseISO(text)
	if !ok || !aware {
		return time.Time{}, invalid("occurred_at must be a UTC timestamp")
	}
	now = now.Truncate(time.Microsecond)
	if parsed.Sub(now) > FutureSkewSeconds*time.Second {
		return time.Time{}, invalid("occurred_at is too far in the future")
	}
	if now.Sub(parsed) > MaxEventAgeSeconds*time.Second {
		return time.Time{}, invalid("occurred_at is older than 24 hours")
	}
	return parsed.UTC(), nil
}

// UUID is str(uuid.UUID(text)): braces, the urn:uuid: prefix and hyphens are ignored, 32
// hexadecimal digits must remain, and the result is the lower-case 8-4-4-4-12 form.
func UUID(text string) (string, bool) {
	hex := strings.ReplaceAll(strings.ReplaceAll(text, "urn:", ""), "uuid:", "")
	hex = strings.ReplaceAll(strings.Trim(hex, "{}"), "-", "")
	if len(hex) != 32 {
		return "", false
	}
	for index := 0; index < len(hex); index++ {
		if !isHex(hex[index]) {
			return "", false
		}
	}
	hex = strings.ToLower(hex)
	return hex[0:8] + "-" + hex[8:12] + "-" + hex[12:16] + "-" + hex[16:20] + "-" + hex[20:32], true
}

func isHex(c byte) bool {
	return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F')
}

func uuidField(value any, label string) (string, *ContractError) {
	text, ok := value.(string)
	if ok {
		if parsed, valid := UUID(text); valid {
			return parsed, nil
		}
	}
	return "", invalid(label + " must be a UUID")
}
