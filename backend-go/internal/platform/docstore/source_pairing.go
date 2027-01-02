package docstore

import (
	"crypto/sha256"
	"encoding/hex"
	"math"
	"slices"
	"strings"
	"time"
)

// pairingSkew is SKEW_MARGIN (backend/models/pre_pairing_quarantine.py).
const pairingSkew = 15 * time.Minute

func deviceFields() []string { return []string{"client_device_id", "device_key", "capture_device_key"} }

func pairingFields() []string {
	return append(deviceFields(), "capture_time_trust", "manual_end", "early_recording_opened", "started_at", "finished_at")
}

// pairingAllows mirrors pairing_allows (backend/utils/conversations/media_disclosure.py) after the
// quarantine flags: a capture whose clock is not trusted may be quoted only when it starts after the
// owner paired the device. Python's last resort for an owner without any date is Firebase Auth,
// which this read does not reach, so the capture stays withheld.
func (r *sourceReader) pairingAllows(row map[string]any) (bool, error) {
	if row["capture_time_trust"] != "untrusted" || truthy(row["manual_end"]) || row["early_recording_opened"] == true {
		return true, nil
	}
	captured, ok := earliestTime(row["started_at"], row["finished_at"])
	if !ok || slices.ContainsFunc(deviceFields(), func(name string) bool {
		_, text := row[name].(string)
		return row[name] != nil && !text
	}) {
		return false, nil
	}
	if r.user == nil {
		user := map[string]any{}
		if _, err := r.tx.Get(nil, &user); err != nil {
			return false, err
		}
		r.user = user
	}
	paired, ok := pairingAnchor(r.user, row)
	return ok && !captured.Before(paired.Add(-pairingSkew)), nil
}

// pairingAnchor mirrors resolve_pairing_anchor (backend/utils/conversations/pre_pairing_quarantine.py):
// when the device of the capture was paired, else the owner's first pairing, else the account's creation.
func pairingAnchor(user, row map[string]any) (time.Time, bool) {
	pendants := storedMap(user["paired_pendants"])
	pairedAt := func(pendant any) any { return storedMap(pendant)["first_paired_at"] }
	var device []any
	for _, name := range deviceFields() {
		text, ok := row[name].(string)
		key := strings.TrimSpace(text)
		if !ok || key == "" {
			continue
		}
		sum := sha256.Sum256([]byte(strings.ToLower(key)))
		for _, stored := range []string{hex.EncodeToString(sum[:])[:32], strings.ToLower(key), key} {
			device = append(device, pairedAt(pendants[stored]))
		}
	}
	first := []any{user["first_device_paired_at"]}
	for _, pendant := range pendants {
		first = append(first, pairedAt(pendant))
	}
	for _, dates := range [][]any{device, first, {user["first_pairing_seen_at"]}, {user["created_at"]}} {
		if at, ok := earliestTime(dates...); ok {
			return at, true
		}
	}
	return time.Time{}, false
}

// storedMap is a stored map, or nil for any other value.
func storedMap(value any) map[string]any {
	if fields, ok := value.(map[string]any); ok {
		return fields
	}
	return nil
}

func earliestTime(values ...any) (time.Time, bool) {
	var times []time.Time
	for _, value := range values {
		if at, ok := sourceTime(value); ok {
			times = append(times, at)
		}
	}
	if len(times) == 0 {
		return time.Time{}, false
	}
	return slices.MinFunc(times, time.Time.Compare), true
}

// sourceTime mirrors utc_datetime: a stored time, ISO text or positive epoch seconds, at Python's
// microsecond.
func sourceTime(value any) (time.Time, bool) {
	var epoch float64
	switch v := value.(type) {
	case time.Time:
		return v.UTC().Truncate(time.Microsecond), !v.IsZero()
	case string:
		return isoTime(strings.TrimSpace(v))
	case int64:
		epoch = float64(v)
	case float64:
		epoch = v
	}
	if !(epoch > 0) || epoch >= 253402300800 { // Year 10000.
		return time.Time{}, false
	}
	whole, fraction := math.Modf(epoch)
	return time.Unix(int64(whole), int64(math.RoundToEven(fraction*1e6))*1000).UTC(), true
}

// isoTime reads the ISO 8601 forms that a stored time takes. Text without an offset is UTC. Any
// other form is no time, which keeps the capture withheld. This package cannot use pyvalue: the
// shadow worker imports it and allows no further package.
func isoTime(text string) (time.Time, bool) {
	if len(text) > len(time.DateOnly) && text[len(time.DateOnly)] == ' ' {
		text = strings.Replace(text, " ", "T", 1)
	}
	for _, clock := range []string{"2006-01-02T15:04:05", "2006-01-02T15:04"} {
		for _, zone := range []string{"Z07:00", "-0700", ""} {
			if at, err := time.Parse(clock+zone, text); err == nil {
				return at.UTC().Truncate(time.Microsecond), true
			}
		}
	}
	at, err := time.Parse(time.DateOnly, text)
	return at, err == nil
}

// truthy is Python's bool() over the values that Firestore decodes.
func truthy(value any) bool {
	switch v := value.(type) {
	case nil:
		return false
	case bool:
		return v
	case string:
		return v != ""
	case int64:
		return v != 0
	case float64:
		return v != 0
	case []any:
		return len(v) != 0
	case map[string]any:
		return len(v) != 0
	default:
		return true
	}
}
