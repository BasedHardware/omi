package playback

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// ErrPairingUnknown means only Firebase Auth, which these reads do not reach, dates the account
// an untrusted capture has to be newer than.
var ErrPairingUnknown = errors.New("playback: account date unknown")

// skewMargin is pre_pairing_quarantine.SKEW_MARGIN.
const skewMargin = 15 * time.Minute

// PairingRuleFields is what PairingAllows reads of a row, for queries that name their fields.
func PairingRuleFields() []string {
	return slices.Concat(PairingReadFields(), deviceKeys(), []string{
		"capture_time_trust", "manual_end", "started_at", "finished_at", "early_recording_opened",
	})
}

func deviceKeys() []string { return []string{"client_device_id", "device_key", "capture_device_key"} }

// PairingAllows is media_disclosure.pairing_allows: a capture whose clock is not trusted is shown
// only when it ends up after the owner's device was paired. Quarantine stamps came later than
// some of these rows. Every other row is allowed without a call to owner, which reads the
// account's own document.
func PairingAllows(row Doc, owner func() (Doc, error)) (bool, error) {
	if Quarantined(row) {
		return false, nil
	}
	// early_recording_opened (OPENED_FIELD): Support opened exactly this recording or card for its owner.
	if row["capture_time_trust"] != "untrusted" || Truthy(row["manual_end"]) || row["early_recording_opened"] == true {
		return true, nil
	}
	for _, name := range deviceKeys() {
		if _, text := row[name].(string); row[name] != nil && !text {
			return false, nil
		}
	}
	captured := earliest(row["started_at"], row["finished_at"])
	if captured.IsZero() {
		return false, nil
	}
	user, err := owner()
	if err != nil {
		return false, err
	}
	at, err := anchor(row, user)
	return err == nil && !captured.Before(at.Add(-skewMargin)), err
}

// anchor is resolve_pairing_anchor: when the capture's device was paired, else the owner's first
// pairing, else the account's creation. Python's last resort is the Firebase Auth record.
func anchor(row, user Doc) (time.Time, error) {
	pendants := Map(user["paired_pendants"])
	var device []any
	for _, name := range deviceKeys() {
		key := strings.TrimSpace(Text(row[name]))
		if key == "" {
			continue
		}
		sum := sha256.Sum256([]byte(strings.ToLower(key)))
		for _, stored := range []string{hex.EncodeToString(sum[:])[:32], strings.ToLower(key), key} {
			device = append(device, pairedAt(pendants[stored]))
		}
	}
	paired := []any{user["first_device_paired_at"]}
	for _, pendant := range pendants {
		paired = append(paired, pairedAt(pendant))
	}
	for _, dates := range [][]any{device, paired, {user["first_pairing_seen_at"]}, {user["created_at"]}} {
		if at := earliest(dates...); !at.IsZero() {
			return at, nil
		}
	}
	return time.Time{}, ErrPairingUnknown
}

func pairedAt(pendant any) any { return Map(pendant)["first_paired_at"] }

// Map is the value as a stored map, nil if it is anything else.
func Map(v any) Doc {
	if fields, ok := v.(Doc); ok {
		return fields
	}
	return nil
}

// earliest is the first of the readable times, or the zero time.
func earliest(values ...any) time.Time {
	var times []time.Time
	for _, v := range values {
		if at, ok := StoredInstant(v); ok {
			times = append(times, at)
		}
	}
	if len(times) == 0 {
		return time.Time{}
	}
	return slices.MinFunc(times, time.Time.Compare)
}

// StoredInstant is pre_pairing_quarantine.utc_datetime: a stored time, an ISO 8601 string or positive
// epoch seconds, in UTC at Python's microsecond. Anything else is None, which every caller
// reads as time it cannot vouch for.
func StoredInstant(v any) (time.Time, bool) {
	switch x := v.(type) {
	case time.Time:
		return x.UTC().Truncate(time.Microsecond), true
	case string:
		return isoFormat(strings.TrimSpace(x))
	}
	epoch, ok := Number(v)
	if !ok || !(epoch > 0) || epoch >= 253402300800 { // year 10000
		return time.Time{}, false
	}
	whole, fraction := math.Modf(epoch)
	return time.Unix(int64(whole), int64(math.RoundToEven(fraction*1e6))*1000).UTC(), true
}

// isoFormat is datetime.fromisoformat of Python 3.11, except for week dates; naive reads as UTC.
func isoFormat(s string) (time.Time, bool) {
	s = strings.ReplaceAll(s, "Z", "+00:00")
	layout := "20060102"
	if len(s) > 4 && s[4] == '-' {
		layout = "2006-01-02"
	}
	if len(s) < len(layout) {
		return time.Time{}, false
	}
	day, err := time.Parse(layout, s[:len(layout)])
	if err != nil || day.Year() == 0 {
		return time.Time{}, false
	}
	if len(s) == len(layout) {
		return day, true
	}
	// Any one character separates the time.
	_, width := utf8.DecodeRuneInString(s[len(layout):])
	clock := s[len(layout)+width:]
	var offset time.Duration
	if sign := strings.IndexAny(clock, "+-"); sign >= 0 {
		var ok bool
		if offset, ok = isoClock(clock[sign+1:], 99); !ok || offset >= 24*time.Hour {
			return time.Time{}, false
		}
		if offset < time.Second {
			offset = 0
		}
		if clock[sign] == '-' {
			offset = -offset
		}
		// Before an offset, Python ignores one character too many.
		clock = clock[:sign]
		if _, exact := isoClock(clock, 59); !exact && clock != "" {
			clock = clock[:len(clock)-1]
		}
	}
	past, ok := isoClock(clock, 59)
	return day.Add(past - offset), ok && past < 24*time.Hour
}

// isoClock reads HH, HH:MM or HH:MM:SS, with or without the colons, and a fraction of a second.
func isoClock(s string, most int64) (time.Duration, bool) {
	var total time.Duration
	if point := strings.IndexAny(s, ".,"); point >= 0 {
		digits := s[point+1:]
		if digits == "" || strings.Trim(digits, "0123456789") != "" {
			return 0, false
		}
		micros, err := strconv.ParseInt((digits + "00000")[:6], 10, 64)
		if err != nil {
			return 0, false
		}
		total, s = time.Duration(micros)*time.Microsecond, s[:point]
	}
	if len(s) > 2 && s[2] != ':' {
		if len(s)%2 != 0 {
			return 0, false
		}
		s = s[:2] + ":" + s[2:4] + strings.TrimSuffix(":"+s[4:], ":")
	}
	parts := strings.Split(s, ":")
	if len(parts) > 3 {
		return 0, false
	}
	for i, part := range parts {
		n, err := strconv.ParseUint(part, 10, 8)
		if err != nil || len(part) != 2 || i > 0 && int64(n) > most {
			return 0, false
		}
		total += time.Duration(n) * []time.Duration{time.Hour, time.Minute, time.Second}[i]
	}
	return total, true
}

// Truthy is Python's bool() over the values docstore decodes.
func Truthy(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case string:
		return x != ""
	case []any:
		return len(x) > 0
	case Doc:
		return len(x) > 0
	case []byte:
		return len(x) > 0
	case int64:
		return x != 0
	case float64:
		return x != 0
	default:
		return true
	}
}
