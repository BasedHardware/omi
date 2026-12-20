package session

import (
	"bytes"
	"encoding/json"
	"math"
	"time"
)

// IntKind says how a document stored an integer field. The native Finish
// checks distinguish a missing field, an explicit null, a true integer and
// any other value such as a boolean or a float.
type IntKind uint8

const (
	// IntAbsent is a field the document does not have.
	IntAbsent IntKind = iota
	// IntNull is a field stored as null.
	IntNull
	// IntInteger is a field stored as an integer.
	IntInteger
	// IntOther is a field stored as any other type.
	IntOther
)

// Int is an integer document field together with how it was stored.
type Int struct {
	Value int64
	Kind  IntKind
}

// IntValue is a stored integer.
func IntValue(v int64) Int { return Int{Value: v, Kind: IntInteger} }

// IntOf classifies a decoded document value. Firestore decodes integers as
// int64; a boolean is never an integer.
func IntOf(v any) Int {
	switch n := v.(type) {
	case nil:
		return Int{Kind: IntNull}
	case int64:
		return IntValue(n)
	case int:
		return IntValue(int64(n))
	}
	return Int{Kind: IntOther}
}

// Missing reports whether a lookup of the field yields None.
func (i Int) Missing() bool { return i.Kind == IntAbsent || i.Kind == IntNull }

// Is reports whether the field holds exactly the integer v.
func (i Int) Is(v int64) bool { return i.Kind == IntInteger && i.Value == v }

// Positive returns the value of an integer field of at least one.
func (i Int) Positive() (int64, bool) { return i.Value, i.Kind == IntInteger && i.Value >= 1 }

// FloatOf returns a numeric document value, or zero for anything else. Every
// caller treats zero as absent because a seal or capture clock is positive.
func FloatOf(v any) float64 {
	switch n := v.(type) {
	case float64:
		return n
	case int64:
		return float64(n)
	case int:
		return float64(n)
	}
	return 0
}

// Truthy applies Python truthiness to a decoded document value. Adapters use
// it for block fields such as record_upload_sessions, which hold maps.
func Truthy(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case string:
		return x != ""
	case int64:
		return x != 0
	case int:
		return x != 0
	case float64:
		return x != 0
	case time.Time:
		return true
	case map[string]any:
		return len(x) > 0
	case map[string]string:
		return len(x) > 0
	case []any:
		return len(x) > 0
	case []string:
		return len(x) > 0
	case []map[string]any:
		return len(x) > 0
	case []byte:
		return len(x) > 0
	case json.RawMessage:
		return len(x) > 0
	}
	return true
}

func sameTime(a, b time.Time) bool {
	if a.IsZero() || b.IsZero() {
		return a.IsZero() && b.IsZero()
	}
	return a.Equal(b)
}

func sameFloat(a, b *float64) bool {
	if a == nil || b == nil {
		return a == nil && b == nil
	}
	return *a == *b
}

// present reports whether raw JSON holds a value other than null.
func present(raw json.RawMessage) bool {
	trimmed := bytes.TrimSpace(raw)
	return len(trimmed) > 0 && !bytes.Equal(trimmed, []byte("null"))
}

// sameJSON compares two JSON values as decoded data, so key order and
// number spelling do not matter.
func sameJSON(a, b json.RawMessage) bool {
	if !present(a) || !present(b) {
		return present(a) == present(b)
	}
	var left, right any
	if json.Unmarshal(a, &left) != nil || json.Unmarshal(b, &right) != nil {
		return false
	}
	ca, errA := json.Marshal(left)
	cb, errB := json.Marshal(right)
	if errA != nil || errB != nil {
		return false
	}
	return bytes.Equal(ca, cb)
}

func finite(v float64) bool { return !math.IsNaN(v) && !math.IsInf(v, 0) }
