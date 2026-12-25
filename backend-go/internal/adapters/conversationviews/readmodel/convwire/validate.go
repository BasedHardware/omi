package convwire

import (
	"fmt"
	"time"
	"unicode/utf8"
)

// checkGoType refuses a Go value docstore does not produce.
func checkGoType(v any) error {
	switch v.(type) {
	case nil, bool, string, int, int64, float64, time.Time, []byte, map[string]any, []any:
		return nil
	}
	return unproven("Go type %T", v)
}

func (e *encoder) validate(t *typ, v any) (any, error) {
	if err := checkGoType(v); err != nil {
		return nil, err
	}
	if t.before != "" {
		var err error
		if v, err = beforeValidator(t, v); err != nil {
			return nil, err
		}
	}
	switch t.kind {
	case kindOptional:
		if v == nil {
			return none(), nil
		}
		return e.validate(t.elem, v)
	case kindStr:
		return validateStr(t, v)
	case kindInt:
		return validateInt(t, v)
	case kindFloat:
		return validateFloat(t, v)
	case kindBool:
		return validateBool(t, v)
	case kindDatetime:
		return validateDatetime(t, v)
	case kindLiteral:
		return validateLiteral(t, v)
	case kindAny:
		return v, checkAny(v)
	case kindDict:
		return e.validateDict(t, v)
	case kindList:
		return e.validateList(t, v)
	case kindModel:
		return e.validateModel(t.model, v)
	}
	return nil, unproven("type kind %d", t.kind)
}

func validateStr(t *typ, v any) (any, error) {
	var s string
	switch x := v.(type) {
	case string:
		s = x
	case []byte:
		if !utf8.Valid(x) {
			return nil, invalid("bytes are not UTF-8")
		}
		if t.before != "" || t.strip {
			return nil, unproven("bytes skip the raw string bound")
		}
		s = string(x)
	default:
		return nil, invalid("not a string")
	}
	if !utf8.ValidString(s) {
		return nil, unproven("string is not UTF-8")
	}
	if t.strip {
		if t.before != "bound_strip" {
			return nil, unproven("strip_whitespace without the raw bound")
		}
		s = pyStrip(s)
	}
	if n := pyLen(s); (t.minLen > 0 && n < t.minLen) || (t.maxLen > 0 && n > t.maxLen) {
		return nil, invalid("string length %d", n)
	}
	if t.pattern != "" {
		match, known := matchPattern(t.pattern, s)
		if !known {
			return nil, unproven("pattern %s", t.pattern)
		}
		if !match {
			return nil, invalid("string does not match %s", t.pattern)
		}
	}
	return s, nil
}

// matchPattern checks the two patterns the models declare; known is false for any other.
// Rust's \d also matches non-ASCII digits, which Python's date parse then rejects anyway.
func matchPattern(pattern, s string) (match, known bool) {
	switch pattern {
	case `^\d{4}-\d{2}-\d{2}$`:
		return len(s) == 10 && s[4] == '-' && s[7] == '-' &&
			digits(s[0:4]) >= 0 && digits(s[5:7]) >= 0 && digits(s[8:10]) >= 0, true
	case `^[a-f0-9]{64}$`:
		if len(s) != 64 {
			return false, true
		}
		for i := range len(s) {
			if (s[i] < '0' || s[i] > '9') && (s[i] < 'a' || s[i] > 'f') {
				return false, true
			}
		}
		return true, true
	}
	return false, false
}

func validateInt(t *typ, v any) (any, error) {
	var n int64
	switch x := v.(type) {
	case int64:
		n = x
	case int:
		n = int64(x)
	case bool:
		if t.strict {
			return nil, invalid("bool into a strict int")
		}
		if x {
			n = 1
		}
	case float64:
		if t.strict || x != x || x != float64(int64(x)) || x >= 9.2e18 || x <= -9.2e18 {
			return nil, invalid("float %v into an int", x)
		}
		n = int64(x)
	case string, []byte:
		return nil, unproven("text into an int")
	default:
		return nil, invalid("not an int")
	}
	if err := bounds(t, float64(n)); err != nil {
		return nil, err
	}
	return n, nil
}

func validateFloat(t *typ, v any) (any, error) {
	var f float64
	switch x := v.(type) {
	case float64:
		f = x
	case int64:
		f = float64(x)
	case int:
		f = float64(x)
	case bool:
		if x {
			f = 1
		}
	case string, []byte:
		return nil, unproven("text into a float")
	default:
		return nil, invalid("not a float")
	}
	if t.strict {
		return nil, unproven("strict float")
	}
	if t.finite && (f != f || f > maxFloat || f < -maxFloat) {
		return nil, invalid("float is not finite")
	}
	if err := bounds(t, f); err != nil {
		return nil, err
	}
	return f, nil
}

func bounds(t *typ, f float64) error {
	if t.ge != nil && !(f >= *t.ge) {
		return invalid("%v below %v", f, *t.ge)
	}
	if t.le != nil && !(f <= *t.le) {
		return invalid("%v above %v", f, *t.le)
	}
	return nil
}

func validateBool(t *typ, v any) (any, error) {
	switch x := v.(type) {
	case bool:
		return x, nil
	case int64, int, float64:
		if t.strict {
			return nil, invalid("number into a strict bool")
		}
		f, _ := number(x)
		switch f {
		case 0:
			return false, nil
		case 1:
			return true, nil
		}
		return nil, invalid("number %v into a bool", f)
	case string, []byte:
		return nil, unproven("text into a bool")
	}
	return nil, invalid("not a bool")
}

func validateDatetime(t *typ, v any) (any, error) {
	var p pyTime
	var err error
	switch x := v.(type) {
	case time.Time:
		p, err = awareTime(x)
	case string:
		p, err = parseDatetime(x)
	case int64, int, float64, bool:
		return nil, unproven("number into a datetime")
	default:
		return nil, invalid("not a datetime")
	}
	if err != nil {
		return nil, err
	}
	if t.aware && p.naive {
		return nil, invalid("naive datetime into an aware one")
	}
	return p, nil
}

func validateLiteral(t *typ, v any) (any, error) {
	for _, lit := range t.lits {
		switch want := lit.(type) {
		case string:
			if s, ok := v.(string); ok && s == want {
				return s, nil
			}
		case int64:
			if f, ok := number(v); ok && f == float64(want) {
				return want, nil
			}
		}
	}
	if _, ok := v.(string); ok && t.missing != "" {
		return t.missing, nil
	}
	if _, ok := v.([]byte); ok {
		return nil, unproven("bytes into a literal")
	}
	return nil, invalid("%v is not one of %v", v, t.lits)
}

func (e *encoder) validateDict(t *typ, v any) (any, error) {
	m, ok := v.(map[string]any)
	if !ok {
		return nil, invalid("not a dict")
	}
	if t.elem == nil {
		return m, checkAny(m)
	}
	out := make(map[string]any, len(m))
	for key, raw := range m {
		val, err := e.validate(t.elem, raw)
		if err != nil {
			return nil, fmt.Errorf("[%q]: %w", key, err)
		}
		out[key] = val
	}
	return out, nil
}

func (e *encoder) validateList(t *typ, v any) (any, error) {
	items, ok := v.([]any)
	if !ok {
		return nil, invalid("not a list")
	}
	if (t.minLen > 0 && len(items) < t.minLen) || (t.maxLen > 0 && len(items) > t.maxLen) {
		return nil, invalid("list length %d", len(items))
	}
	out := make([]any, len(items))
	for i, raw := range items {
		val, err := e.validate(t.elem, raw)
		if err != nil {
			return nil, fmt.Errorf("[%d]: %w", i, err)
		}
		out[i] = val
	}
	return out, nil
}

// checkAny accepts a value Pydantic keeps as is in an Any field and can serialize.
func checkAny(v any) error {
	switch x := v.(type) {
	case map[string]any:
		for _, item := range x {
			if err := checkAny(item); err != nil {
				return err
			}
		}
	case []any:
		for _, item := range x {
			if err := checkAny(item); err != nil {
				return err
			}
		}
	default:
		return checkGoType(v)
	}
	return nil
}

func number(v any) (float64, bool) {
	switch x := v.(type) {
	case int64:
		return float64(x), true
	case int:
		return float64(x), true
	case float64:
		return x, true
	case bool:
		if x {
			return 1, true
		}
		return 0, true
	}
	return 0, false
}

// truthy is Python's bool() for the values this package holds.
func truthy(v any) bool {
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
	case []byte:
		return len(x) != 0
	case map[string]any:
		return len(x) != 0
	case []any:
		return len(x) != 0
	case *jobj:
		return len(x.keys) != 0
	}
	return true
}
