package rules

import (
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
	value, err := strconv.Atoi(text)
	if err != nil {
		float, floatErr := strconv.ParseFloat(text, 64)
		if floatErr != nil || float != float64(int(float)) {
			return 0, &Issue{Type: "int_parsing", Field: field, Input: raw}
		}
		value = int(float)
	}
	if issue := bounded(field, raw, float64(value), lowest, highest); issue != nil {
		return 0, issue
	}
	return value, nil
}

// QueryFloat parses a float query parameter and applies the bounds.
func QueryFloat(field, raw string, lowest, highest Bound) (float64, *Issue) {
	value, err := strconv.ParseFloat(strings.TrimSpace(raw), 64)
	if err != nil {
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
	case highest.Set && value > highest.Value:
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
