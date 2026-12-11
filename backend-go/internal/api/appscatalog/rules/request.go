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

// QueryInt parses an integer query parameter as pydantic does: an optional sign and
// digits, or a float text with a zero fraction; then the bounds.
func QueryInt(field, raw string, lowest, highest Bound) (int, *Issue) {
	text := strings.TrimSpace(raw)
	whole, fraction, decimal := strings.Cut(text, ".")
	if decimal && (fraction == "" || strings.Trim(fraction, "0") != "") {
		return 0, &Issue{Type: "int_parsing", Field: field, Input: raw}
	}
	// Only separators between digits are valid. Parse in base ten even with leading zeros.
	if strings.Contains(whole, "_") && validSeparators(whole) {
		whole = strings.ReplaceAll(whole, "_", "")
	}
	value, err := strconv.Atoi(whole)
	if err != nil {
		return 0, &Issue{Type: "int_parsing", Field: field, Input: raw}
	}
	if issue := bounded(field, raw, float64(value), lowest, highest); issue != nil {
		return 0, issue
	}
	return value, nil
}

func validSeparators(text string) bool {
	for i := range text {
		if text[i] == '_' && (i == 0 || i+1 == len(text) || text[i-1] < '0' || text[i-1] > '9' || text[i+1] < '0' || text[i+1] > '9') {
			return false
		}
	}
	return true
}

// QueryFloat parses a float query parameter and applies the bounds.
func QueryFloat(field, raw string, lowest, highest Bound) (float64, *Issue) {
	value, err := strconv.ParseFloat(strings.TrimSpace(raw), 64)
	if err != nil || strings.ContainsAny(raw, "xX") {
		return 0, &Issue{Type: "float_parsing", Field: field, Input: raw}
	}
	if issue := bounded(field, raw, value, lowest, highest); issue != nil {
		return 0, issue
	}
	return value, nil
}

func bounded(field, raw string, value float64, lowest, highest Bound) *Issue {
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
