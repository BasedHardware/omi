package rules

import (
	"math"
	"strconv"
	"strings"
)

// Issue is one refused query parameter, in pydantic's vocabulary.
type Issue struct {
	// Type is pydantic's error type.
	Type string
	// Field is the query parameter's name.
	Field string
	// Input is the raw value.
	Input string
}

// Bound is an inclusive limit on a number; Set is false for no limit.
type Bound struct {
	Value float64
	Set   bool
}

// Limit returns an inclusive bound.
func Limit(value float64) Bound { return Bound{Value: value, Set: true} }

// QueryFloat parses a float query parameter and applies the bounds.
func QueryFloat(field, raw string, lowest, highest Bound) (float64, *Issue) {
	value, err := strconv.ParseFloat(strings.TrimSpace(raw), 64)
	if (err != nil && !math.IsInf(value, 0)) || strings.ContainsAny(raw, "xX") {
		return 0, &Issue{Type: "float_parsing", Field: field, Input: raw}
	}
	if issue := CheckBounds(field, raw, value, lowest, highest); issue != nil {
		return 0, issue
	}
	return value, nil
}

// CheckBounds checks a parsed scalar against its inclusive query bounds.
func CheckBounds(field, raw string, value float64, lowest, highest Bound) *Issue {
	switch {
	case lowest.Set && value < lowest.Value:
		return &Issue{Type: "greater_than_equal", Field: field, Input: raw}
	case highest.Set && (math.IsNaN(value) || value > highest.Value):
		return &Issue{Type: "less_than_equal", Field: field, Input: raw}
	default:
		return nil
	}
}

// QueryBool parses a boolean query parameter with pydantic's accepted spellings.
func QueryBool(field, raw string) (bool, *Issue) {
	switch strings.ToLower(raw) {
	case "1", "true", "t", "yes", "y", "on":
		return true, nil
	case "0", "false", "f", "no", "n", "off":
		return false, nil
	default:
		return false, &Issue{Type: "bool_parsing", Field: field, Input: raw}
	}
}
