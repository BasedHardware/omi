package homeproject

// Where Python raises on a row (the raise rule): each helper records a RaiseError reason at
// the exact point Python's own code would raise, and otherwise behaves as Python does.

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// structuredGet is row.get('structured') or {} where Python then calls .get on it: a truthy
// value that is not a dict raises.
func (p *projector) structuredGet(row map[string]any) map[string]any {
	if v := row[keyStructured]; truthy(v) {
		if _, ok := asMap(v); !ok {
			p.raise("structured_not_dict")
		}
	}
	return structuredOf(row)
}

// setTitle is {**(row.get('structured') or {}), 'title': title} on the row's own copy; a
// truthy value that is not a dict raises.
func (p *projector) setTitle(row map[string]any, title any) {
	m, ok := asMap(row[keyStructured])
	if !ok {
		if truthy(row[keyStructured]) {
			p.raise("structured_not_dict")
		}
		m = map[string]any{}
		row[keyStructured] = m
	}
	m[keyTitle] = title
}

// inSet is `v in frozenset(members)`: a dict or list value is unhashable and raises.
func (p *projector) inSet(v any, field string, members ...string) bool {
	switch v.(type) {
	case []any, map[string]any, readmodel.Row, readmodel.Served:
		p.raise("unhashable_" + field)
		return false
	}
	for _, m := range members {
		if v == m {
			return true
		}
	}
	return false
}

// iterate is `for x in v or []`: a truthy value that is not iterable (a number, a bool, a
// datetime) raises. A string, bytes or a dict iterates, but never yields a dict.
func (p *projector) iterate(v any, field string) []any {
	switch x := v.(type) {
	case []any:
		return x
	case string, []byte, map[string]any, readmodel.Row, readmodel.Served:
		return nil
	}
	if truthy(v) {
		p.raise(field + "_not_iterable")
	}
	return nil
}

// pyDict is dict(v) for a locked row's structured. A dict stays, and an empty string, list
// or bytes value is an empty dict. Python raises on None, a number, a bool, a datetime and a
// non-empty string or bytes value. A non-empty list is refused too: dict() accepts a list of
// pairs, but Go cannot keep their order or their non-string keys.
func pyDict(v any) (map[string]any, bool) {
	if m, ok := asMap(v); ok {
		return m, true
	}
	switch x := v.(type) {
	case string:
		return map[string]any{}, x == ""
	case []byte:
		return map[string]any{}, len(x) == 0
	case []any:
		return map[string]any{}, len(x) == 0
	}
	return nil, false
}

// Python's timedelta holds at most 999,999,999 days, and a datetime years 1 to 9999.
const (
	maxTimedeltaSeconds = 999_999_999*86400 + 86399
	minTimedeltaSeconds = -999_999_999 * 86400
)

// addSeconds is t + timedelta(seconds=secs): either one out of Python's range raises.
func (p *projector) addSeconds(t time.Time, secs int64) time.Time {
	if secs > maxTimedeltaSeconds || secs < minTimedeltaSeconds {
		p.raise("datetime_overflow")
		return t
	}
	out := time.Unix(t.Unix()+secs, int64(t.Nanosecond())).UTC()
	if out.Year() < 1 || out.Year() > 9999 {
		p.raise("datetime_overflow")
	}
	return out
}
