package apix

import (
	"encoding/json"
	"errors"
	"strconv"
)

// ErrPythonJSONLimit represents a Python decoder limit (ValueError or
// RecursionError), distinct from a malformed document (JSONDecodeError).
var ErrPythonJSONLimit = errors.New("python JSON decoder limit exceeded")

type pyNumberField struct {
	key   string
	value float64
	limit bool
}

func (f *pyNumberField) capture(key, value []rune) {
	var name string
	if json.Unmarshal([]byte(string(key)), &name) != nil || name != f.key {
		return
	}
	// Last occurrence wins. A non-number clears a previous number.
	f.value = 0
	if number, err := strconv.ParseFloat(string(value), 64); err == nil {
		f.value = number
	}
}

// PythonJSONNumber validates a json.loads document and reads one top-level
// numeric field, leaving all other numbers (including infinities) unconverted.
// Missing and non-numeric fields return zero.
func PythonJSONNumber(text []rune, key string) (float64, error) {
	field := pyNumberField{key: key}
	p := pyScanner{s: text, field: &field}
	end, failure := p.value(p.ws(0))
	if field.limit {
		return 0, ErrPythonJSONLimit
	}
	if failure != nil || p.ws(end) != len(text) {
		return 0, errors.New("invalid JSON")
	}
	return field.value, nil
}
