package rules

import (
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"
)

// FieldError is one entry of FastAPI's 422 body: {"loc": [...], "type": ..., "msg": ...}.
// Loc holds strings and, for a JSON syntax error, the byte offset. Input is the offending
// value as FastAPI echoes it: the raw query string, or the JSON value from the body; nil
// for a missing parameter. Context carries the constraint that was violated.
type FieldError struct {
	Loc     []any
	Type    string
	Msg     string
	Input   any
	Context map[string]any
}

const (
	msgMissing    = "Field required"
	msgIntParsing = "Input should be a valid integer, unable to parse string as an integer"
	maxIntDigits  = 4300
	// boundDigits is how many digits an in-range bounded value can have; a longer number
	// is beyond any bound this unit declares.
	boundDigits = 9
)

// IntParam describes an integer query parameter as the Python route declares it.
type IntParam struct {
	Name     string
	Required bool
	Default  int
	// Bounded says Min and Max apply (FastAPI's ge and le).
	Bounded bool
	Min     int
	Max     int
}

// LastValue is the value FastAPI reads for a scalar query parameter: the last one sent.
func LastValue(values []string) (string, bool) {
	if len(values) == 0 {
		return "", false
	}
	return values[len(values)-1], true
}

// QueryInt validates an integer query parameter as pydantic does for a string input:
// surrounding whitespace, a sign, "_" between digits and a ".0" fraction are accepted;
// an empty value is not. An unbounded parameter's value is returned as 0 when it does not
// fit an int: the routes that declare one never read it.
func QueryInt(p IntParam, values []string) (int, *FieldError) {
	raw, present := LastValue(values)
	if !present {
		if p.Required {
			return 0, &FieldError{Loc: []any{"query", p.Name}, Type: "missing", Msg: msgMissing}
		}
		return p.Default, nil
	}
	negative, digits, ok := intShape(raw)
	if !ok {
		return 0, &FieldError{Loc: []any{"query", p.Name}, Type: "int_parsing", Msg: msgIntParsing, Input: raw}
	}
	if len(digits) > maxIntDigits {
		return 0, &FieldError{
			Loc: []any{"query", p.Name}, Type: "int_parsing_size", Input: raw,
			Msg: "Unable to parse input string as an integer, exceeded maximum size",
		}
	}
	// Up to boundDigits digits always fit an int; anything longer is only compared with
	// the bounds by its sign.
	value, fits := 0, false
	if len(digits) <= boundDigits {
		if parsed, err := strconv.Atoi("0" + digits); err == nil {
			value, fits = parsed, true
		}
		if negative {
			value = -value
		}
	}
	if !p.Bounded {
		return value, nil
	}
	if (fits && value < p.Min) || (!fits && negative) {
		return 0, &FieldError{
			Loc: []any{"query", p.Name}, Type: "greater_than_equal", Input: raw,
			Msg:     "Input should be greater than or equal to " + strconv.Itoa(p.Min),
			Context: map[string]any{"ge": p.Min},
		}
	}
	if !fits || value > p.Max {
		return 0, &FieldError{
			Loc: []any{"query", p.Name}, Type: "less_than_equal", Input: raw,
			Msg:     "Input should be less than or equal to " + strconv.Itoa(p.Max),
			Context: map[string]any{"le": p.Max},
		}
	}
	return value, nil
}

// intShape reads pydantic's integer-from-string grammar and returns the sign and the
// digits without leading zeros or underscores.
func intShape(raw string) (negative bool, digits string, ok bool) {
	s := strings.TrimSpace(raw)
	if s != "" && (s[0] == '+' || s[0] == '-') {
		negative = s[0] == '-'
		s = s[1:]
	}
	whole, rest, ok := digitRun(s)
	if !ok || whole == "" {
		return false, "", false
	}
	if rest != "" {
		zeros := strings.TrimPrefix(rest, ".")
		if zeros == rest || zeros == "" || strings.Trim(zeros, "0") != "" {
			return false, "", false
		}
	}
	return negative, strings.TrimLeft(whole, "0"), true
}

// QueryLiteral validates a query parameter that must be one of a closed set of strings.
// With no value sent it returns fallback, or a "missing" error when fallback is empty.
func QueryLiteral(name string, values []string, allowed []string, fallback string) (string, *FieldError) {
	raw, present := LastValue(values)
	if !present {
		if fallback == "" {
			return "", &FieldError{Loc: []any{"query", name}, Type: "missing", Msg: msgMissing}
		}
		return fallback, nil
	}
	if slices.Contains(allowed, raw) {
		return raw, nil
	}
	return "", literalError([]any{"query", name}, allowed, raw)
}

func literalError(loc []any, allowed []string, input any) *FieldError {
	quoted := make([]string, len(allowed))
	for i, item := range allowed {
		quoted[i] = "'" + item + "'"
	}
	list := quoted[0]
	if n := len(quoted); n > 1 {
		list = strings.Join(quoted[:n-1], ", ") + " or " + quoted[n-1]
	}
	return &FieldError{
		Loc: loc, Type: "literal_error", Msg: "Input should be " + list, Input: input,
		Context: map[string]any{"expected": list},
	}
}

// QueryString validates a string query parameter with a maximum length in characters.
func QueryString(name string, values []string, maxChars int) *FieldError {
	raw, present := LastValue(values)
	if !present || utf8.RuneCountInString(raw) <= maxChars {
		return nil
	}
	return &FieldError{
		Loc: []any{"query", name}, Type: "string_too_long", Input: raw,
		Msg:     "String should have at most " + strconv.Itoa(maxChars) + " characters",
		Context: map[string]any{"max_length": maxChars},
	}
}

// RequiredQuery validates a required string query parameter. An empty value is a value.
func RequiredQuery(name string, values []string) (string, *FieldError) {
	raw, present := LastValue(values)
	if !present {
		return "", &FieldError{Loc: []any{"query", name}, Type: "missing", Msg: msgMissing}
	}
	return raw, nil
}

// Collect gathers the errors that are set, in order, as FastAPI reports every parameter
// failure in one response.
func Collect(errs ...*FieldError) []FieldError {
	var out []FieldError
	for _, err := range errs {
		if err != nil {
			out = append(out, *err)
		}
	}
	return out
}
