package apix

import (
	"strconv"
	"strings"
)

// QueryString reads a required scalar. Like FastAPI, it uses the last
// occurrence and distinguishes an empty value from a missing key.
func QueryString(in Input, name string) (string, []Issue) {
	values := in.Query(name)
	if len(values) == 0 {
		return "", []Issue{{Type: "missing", Loc: []any{"query", name}, Msg: "Field required"}}
	}
	return values[len(values)-1], nil
}

// QueryBool accepts the case-insensitive spellings of a non-strict bool.
func QueryBool(in Input, name string) (bool, []Issue) {
	raw, issues := QueryString(in, name)
	if issues != nil {
		return false, issues
	}
	switch strings.ToLower(raw) {
	case "1", "true", "t", "on", "yes", "y":
		return true, nil
	case "0", "false", "f", "off", "no", "n":
		return false, nil
	}
	return false, []Issue{{Type: "bool_parsing", Loc: []any{"query", name}, Input: raw,
		Msg: "Input should be a valid boolean, unable to interpret input"}}
}

// QueryInt accepts decimal integers in Go's int range, including a zero
// fractional part. It never rounds via floating point.
func QueryInt(in Input, name string) (int, []Issue) {
	raw, issues := QueryString(in, name)
	if issues != nil {
		return 0, issues
	}
	value := strings.TrimSpace(raw)
	if whole, frac, ok := strings.Cut(value, "."); ok && frac != "" && strings.Trim(frac, "0") == "" {
		value = whole
	}
	// Pydantic accepts underscores between decimal digits.
	if strings.Contains(value, "_") && decimalSeparators(value) {
		value = strings.ReplaceAll(value, "_", "")
	}
	n, err := strconv.Atoi(value)
	if err != nil {
		return 0, []Issue{{Type: "int_parsing", Loc: []any{"query", name}, Input: raw,
			Msg: "Input should be a valid integer, unable to parse string as an integer"}}
	}
	return n, nil
}

func decimalSeparators(s string) bool {
	digit := func(b byte) bool { return b >= '0' && b <= '9' }
	for i, c := range s {
		if c == '_' && (i == 0 || i+1 == len(s) || !digit(s[i-1]) || !digit(s[i+1])) {
			return false
		}
	}
	return true
}
