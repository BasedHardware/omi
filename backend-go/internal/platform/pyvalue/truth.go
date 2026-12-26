// Package pyvalue preserves Python scalar conversions for values decoded by Go adapters.
// The decoder determines which types can represent an empty value.
package pyvalue

import (
	"encoding/json"
	"strings"
)

// FloatOrBool recognizes only null, booleans and float64 numbers.
func FloatOrBool(value any) bool {
	switch v := value.(type) {
	case nil:
		return false
	case bool:
		return v
	case float64:
		return v != 0
	default:
		return true
	}
}

// Scalar also recognizes strings and Firestore integers. Other objects count as set.
func Scalar(value any) bool {
	switch v := value.(type) {
	case string:
		return v != ""
	case int64:
		return v != 0
	default:
		return FloatOrBool(value)
	}
}

// KnownScalar rejects values outside the scalar types used by speaker identities.
func KnownScalar(value any) bool {
	switch value.(type) {
	case bool, string, int64, float64:
		return Scalar(value)
	default:
		return false
	}
}

// Truthy also checks empty decoded arrays and objects.
func Truthy(value any) bool {
	switch v := value.(type) {
	case []any:
		return len(v) != 0
	case map[string]any:
		return len(v) != 0
	default:
		return Scalar(value)
	}
}

// WithBytes treats a zero-length Firestore blob as empty.
func WithBytes(value any) bool {
	if b, ok := value.([]byte); ok {
		return len(b) != 0
	}
	return Truthy(value)
}

// WithNumber handles decoders using UseNumber. Invalid numbers count as set.
func WithNumber(value any) bool {
	if n, ok := value.(json.Number); ok {
		f, err := n.Float64()
		return err != nil || f != 0
	}
	return Truthy(value)
}

// ParseBool accepts Pydantic boolean forms in decoded Firestore scalars and query strings.
// The second result distinguishes a valid false from invalid input.
func ParseBool(value any) (bool, bool) {
	switch v := value.(type) {
	case bool:
		return v, true
	case int64:
		return v == 1, v == 0 || v == 1
	case float64:
		return v == 1, v == 0 || v == 1
	case string:
		switch strings.ToLower(v) {
		case "1", "true", "t", "on", "yes", "y":
			return true, true
		case "0", "false", "f", "off", "no", "n":
			return false, true
		}
	}
	return false, false
}
