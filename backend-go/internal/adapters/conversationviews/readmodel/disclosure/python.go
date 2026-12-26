package disclosure

import "strings"

// number is a Python int or float; a bool is neither here.
func number(v any) (float64, bool) {
	switch x := v.(type) {
	case int64:
		return float64(x), true
	case float64:
		return x, true
	default:
		return 0, false
	}
}

// field is dict.get(name, missing): a stored null is not missing.
func field(fields map[string]any, name string, missing any) any {
	if v, ok := fields[name]; ok {
		return v
	}
	return missing
}

// as is v when Python's isinstance(v, T) holds, else T's zero value.
func as[T any](v any) T {
	x, ok := v.(T)
	if !ok {
		var zero T
		return zero
	}
	return x
}

// validID is media_disclosure._valid_id.
func validID(v any) (string, bool) {
	id, ok := v.(string)
	return id, ok && id != "" && !strings.Contains(id, "/")
}
