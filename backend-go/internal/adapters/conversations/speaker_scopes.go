package conversations

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"math"
	"slices"
	"strconv"
	"strings"
	"unicode/utf16"
)

// RecordingSpeakerScopes mirrors the Python scope index over the exact
// decoded source. It does not certify creation-time membership.
func RecordingSpeakerScopes(segments []json.RawMessage) ([]string, error) {
	set := make(map[string]struct{})
	for _, raw := range segments {
		var segment struct {
			Scope string `json:"speaker_id_scope"`
		}
		if err := json.Unmarshal(raw, &segment); err != nil {
			return nil, err
		}
		if segment.Scope != "" {
			set[segment.Scope] = struct{}{}
		}
	}
	scopes := make([]string, 0, len(set))
	for scope := range set {
		scopes = append(scopes, scope)
	}
	slices.Sort(scopes)
	return scopes, nil
}

type identityAvailabilityAmounts struct {
	segments, words, timedSegments int64
	segmentSeconds, wordSeconds    float64
	wordSecondsInt                 int64
	wordSecondsFloat               bool
}

func ownerIdentitySnapshot(segments []map[string]any, previous string) (string, map[string]any) {
	normalized, legacy := []byte{'['}, []byte{'['}
	amounts := map[string]identityAvailabilityAmounts{"owner": {}, "known_person": {}, "unknown": {}}
	for i, segment := range segments {
		entry, ok := ownerIdentityRow(segment)
		if !ok {
			return "", nil
		}
		value := amounts[entry.identity]
		if !value.observe(entry) {
			return "", nil
		}
		amounts[entry.identity] = value

		if i > 0 {
			normalized = append(normalized, ',')
		}
		if previous != "" {
			if i > 0 {
				legacy = append(legacy, ',')
			}
			legacy = appendIdentityRow(legacy, entry)
		}
		entry.start, entry.end = normalizeIdentityTime(entry.start), normalizeIdentityTime(entry.end)
		normalized = appendIdentityRow(normalized, entry)
	}
	if previous != "" && previous == identityDigest(legacy) {
		return previous, nil
	}
	deltas := make(map[string]any, 15)
	for identity, value := range amounts {
		value.storeDeltas(deltas, "_"+identity)
	}
	return identityDigest(normalized), deltas
}

type identityObservationRow struct {
	id, start, end, person, wordTime any
	identity                         string
	words                            int64
}

func ownerIdentityRow(segment map[string]any) (identityObservationRow, bool) {
	id, person := identityStoredNumber(segment["id"]), identityStoredNumber(segment["person_id"])
	start, end := identityStoredNumber(segment["start"]), identityStoredNumber(segment["end"])
	isUser := identityStoredNumber(segment["is_user"])
	if !identityScalar(id) || !identityScalar(person) || !identityScalar(start) || !identityScalar(end) || !identityScalar(isUser) {
		return identityObservationRow{}, false
	}
	text, ok := segment["text"].(string)
	if !ok && segment["text"] != nil {
		return identityObservationRow{}, false
	}
	identity := "unknown"
	if identityTruthy(isUser) {
		identity = "owner"
	} else if identityTruthy(person) {
		identity = "known_person"
	}
	return identityObservationRow{
		id: id, start: start, end: end, identity: identity, person: person,
		words:    int64(len(strings.FieldsFunc(text, pythonTranscriptWhitespace))),
		wordTime: identityWordTime(identityStoredNumber(segment["speaker_word_seconds"])),
	}, true
}

func identityScalar(value any) bool {
	switch value.(type) {
	case nil, string, bool, int64, float64:
		return true
	}
	return false
}

func identityTruthy(value any) bool {
	switch typed := value.(type) {
	case bool:
		return typed
	case string:
		return typed != ""
	case int64:
		return typed != 0
	case float64:
		return typed != 0
	default:
		return false
	}
}

func (a *identityAvailabilityAmounts) observe(entry identityObservationRow) bool {
	if s, e := identitySeconds(entry.start), identitySeconds(entry.end); finiteIdentityTime(s) && finiteIdentityTime(e) && e > s {
		a.segmentSeconds += e - s
	}
	a.segments++
	a.words += entry.words
	switch seconds := entry.wordTime.(type) {
	case nil:
		return true
	case float64:
		if !a.wordSecondsFloat {
			a.wordSeconds = float64(a.wordSecondsInt)
			a.wordSecondsFloat = true
		}
		a.wordSeconds += seconds
	case int64:
		if !a.addIntegerWordSeconds(seconds) {
			return false
		}
	case bool:
		if seconds && !a.addIntegerWordSeconds(1) {
			return false
		}
	}
	a.timedSegments++
	return true
}

func (a *identityAvailabilityAmounts) addIntegerWordSeconds(seconds int64) bool {
	if a.wordSecondsFloat {
		a.wordSeconds += float64(seconds)
		return true
	}
	if seconds > math.MaxInt64-a.wordSecondsInt {
		return false
	}
	a.wordSecondsInt += seconds
	return true
}

func (a *identityAvailabilityAmounts) storeDeltas(deltas map[string]any, suffix string) {
	deltas["segments"+suffix] = a.segments
	deltas["segment_seconds"+suffix] = int64(0)
	if a.segments != 0 {
		deltas["segment_seconds"+suffix] = a.segmentSeconds
	}
	deltas["words"+suffix] = a.words
	if a.wordSecondsFloat {
		deltas["word_seconds"+suffix] = a.wordSeconds
	} else {
		deltas["word_seconds"+suffix] = a.wordSecondsInt
	}
	deltas["word_time_segments"+suffix] = a.timedSegments
}

func identityStoredNumber(value any) any {
	switch number := value.(type) {
	case int:
		return int64(number)
	case json.Number:
		if integer, err := number.Int64(); err == nil {
			return integer
		}
		if decimal, err := number.Float64(); err == nil {
			return decimal
		}
		return nil
	default:
		return value
	}
}

func normalizeIdentityTime(value any) any {
	if integer, ok := value.(int64); ok {
		return float64(integer)
	}
	return value
}

func identitySeconds(value any) float64 {
	switch number := value.(type) {
	case float64:
		return number
	case int64:
		return float64(number)
	case bool:
		if number {
			return 1
		}
		return 0
	case string:
		if parsed, err := strconv.ParseFloat(strings.TrimFunc(number, pythonTranscriptWhitespace), 64); err == nil {
			return parsed
		}
	}
	return math.NaN()
}

func finiteIdentityTime(seconds float64) bool {
	return !math.IsNaN(seconds) && !math.IsInf(seconds, 0)
}

func identityWordTime(value any) any {
	switch value.(type) {
	case bool, int64, float64:
		if seconds := identitySeconds(value); finiteIdentityTime(seconds) && seconds >= 0 {
			return value
		}
	}
	return nil
}

func identityDigest(rows []byte) string {
	digest := sha256.Sum256(append(rows, ']'))
	return hex.EncodeToString(digest[:])
}

func appendIdentityRow(dst []byte, row identityObservationRow) []byte {
	dst = append(dst, '[')
	for i, value := range [...]any{row.id, row.start, row.end, row.identity, row.person, row.words, row.wordTime} {
		if i > 0 {
			dst = append(dst, ',')
		}
		switch value := value.(type) {
		case string:
			dst = appendIdentityString(dst, value)
		case int64:
			dst = strconv.AppendInt(dst, value, 10)
		case float64:
			dst = appendIdentityFloat(dst, value)
		case bool:
			dst = strconv.AppendBool(dst, value)
		default:
			dst = append(dst, "null"...)
		}
	}
	return append(dst, ']')
}

// Python's JSON encoder preserves a decimal point on whole floats and uses
// exponential notation at magnitudes below 1e-4 or at least 1e16.
func appendIdentityFloat(dst []byte, seconds float64) []byte {
	switch {
	case math.IsNaN(seconds):
		return append(dst, "NaN"...)
	case math.IsInf(seconds, 1):
		return append(dst, "Infinity"...)
	case math.IsInf(seconds, -1):
		return append(dst, "-Infinity"...)
	case seconds != 0 && (math.Abs(seconds) < 1e-4 || math.Abs(seconds) >= 1e16):
		return strconv.AppendFloat(dst, seconds, 'e', -1, 64)
	}
	start := len(dst)
	dst = strconv.AppendFloat(dst, seconds, 'f', -1, 64)
	if !bytes.ContainsRune(dst[start:], '.') {
		dst = append(dst, '.', '0')
	}
	return dst
}

func appendIdentityString(dst []byte, value string) []byte {
	dst = append(dst, '"')
	for _, r := range value {
		switch {
		case r == '\\' || r == '"':
			dst = append(dst, '\\', byte(r))
		case r >= ' ' && r <= '~':
			dst = append(dst, byte(r))
		case r <= 0xffff:
			if index := strings.IndexRune("\b\f\n\r\t", r); index >= 0 {
				dst = append(dst, '\\', "bfnrt"[index])
			} else {
				dst = fmt.Appendf(dst, `\u%04x`, r)
			}
		default:
			first, second := utf16.EncodeRune(r)
			dst = fmt.Appendf(dst, `\u%04x\u%04x`, first, second)
		}
	}
	return append(dst, '"')
}
