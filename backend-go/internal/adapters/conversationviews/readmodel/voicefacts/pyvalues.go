package voicefacts

// Python value semantics the port needs: json.loads, float(), bool() and numeric types.

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"math"
	"strconv"
	"strings"
	"unicode/utf8"
)

// truthy is Python's bool() over the values a Firestore document decodes to.
func truthy(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case int64:
		return x != 0
	case float64:
		return x != 0
	case string:
		return x != ""
	case []byte:
		return len(x) > 0
	case []any:
		return len(x) > 0
	case map[string]any:
		return len(x) > 0
	}
	return true
}

// isOne is `value == 1` in Python: True, 1 and 1.0 all equal it.
func isOne(v any) bool {
	f, big, ok := number(v)
	return ok && !big && f == 1
}

// number is isinstance(v, (float, int)) with the value as a float. bool is an int in Python.
// big marks an integer whose conversion to float raises OverflowError in Python.
func number(v any) (f float64, big, ok bool) {
	switch x := v.(type) {
	case bool:
		if x {
			return 1, false, true
		}
		return 0, false, true
	case float64:
		return x, false, true
	case int64:
		return float64(x), false, true
	case bigInt:
		return 0, true, true
	}
	return 0, false, false
}

// element is one scalar of np.asarray(value, dtype=np.float64). Strings and bytes parse as
// Python's float() does; any other type, or an integer beyond float range, fails as numpy does.
func element(v any) (float64, bool) {
	switch x := v.(type) {
	case string:
		return pyFloat(x)
	case []byte:
		return pyFloat(string(x))
	case nil:
		return math.NaN(), true
	}
	f, big, ok := number(v)
	return f, ok && !big
}

// pyFloat is Python's float(str): surrounding whitespace, an optional sign, decimal digits
// with single underscores between digits, or inf, infinity and nan in any case.
func pyFloat(s string) (float64, bool) {
	s = strings.TrimSpace(s)
	body := strings.TrimLeft(s, "+-")
	if len(s)-len(body) > 1 || body == "" {
		return 0, false
	}
	switch strings.ToLower(body) {
	case "inf", "infinity":
		return math.Inf(1), true // the sign does not matter: non-finite fails unit
	case "nan":
		return math.NaN(), true
	}
	digits := []byte{}
	for i := 0; i < len(body); i++ {
		ch := body[i]
		switch {
		case ch >= '0' && ch <= '9', ch == '.', ch == 'e', ch == 'E', ch == '+', ch == '-':
			digits = append(digits, ch)
		case ch == '_' && i > 0 && i+1 < len(body) && isDigit(body[i-1]) && isDigit(body[i+1]):
		default:
			return 0, false
		}
	}
	f, err := strconv.ParseFloat(s[:len(s)-len(body)]+string(digits), 64)
	if err != nil && !errors.Is(err, strconv.ErrRange) {
		return 0, false
	}
	return f, true
}

func isDigit(ch byte) bool { return ch >= '0' && ch <= '9' }

// bigInt is a JSON integer too large for a float.
type bigInt struct{}

// Python's json.loads also reads NaN, Infinity and -Infinity. Outside strings they are
// rewritten to number literals Python's json.dumps never writes, then mapped back.
const (
	nanLiteral = "0e-9191919191"
	infLiteral = "1e9191919191"
)

// loadJSON is json.loads over the opened plaintext: integers stay exact enough to compare,
// floats parse as Python's float() does, and the last of duplicate keys wins.
func loadJSON(raw []byte) (any, bool) {
	raw = bytes.TrimPrefix(raw, []byte("\xef\xbb\xbf")) // bytes input: Python decodes as utf-8-sig
	if !utf8.Valid(raw) {
		return nil, false
	}
	dec := json.NewDecoder(bytes.NewReader(pythonTokens(raw)))
	dec.UseNumber()
	var v any
	if err := dec.Decode(&v); err != nil {
		return nil, false
	}
	if _, err := dec.Token(); !errors.Is(err, io.EOF) { // "Extra data"
		return nil, false
	}
	return convertNumbers(v), true
}

func pythonTokens(raw []byte) []byte {
	if !bytes.Contains(raw, []byte("NaN")) && !bytes.Contains(raw, []byte("Infinity")) {
		return raw
	}
	out := make([]byte, 0, len(raw))
	inString := false
	for i := 0; i < len(raw); i++ {
		ch := raw[i]
		if inString {
			out = append(out, ch)
			if ch == '\\' && i+1 < len(raw) {
				i++
				out = append(out, raw[i])
			} else if ch == '"' {
				inString = false
			}
			continue
		}
		minus := len(out) > 0 && out[len(out)-1] == '-'
		switch {
		case ch == '"':
			inString = true
			out = append(out, ch)
		case !minus && bytes.HasPrefix(raw[i:], []byte("NaN")):
			out = append(out, nanLiteral...)
			i += len("NaN") - 1
		case bytes.HasPrefix(raw[i:], []byte("Infinity")):
			out = append(out, infLiteral...) // after '-' this reads as -Infinity
			i += len("Infinity") - 1
		default:
			out = append(out, ch)
		}
	}
	return out
}

func convertNumbers(v any) any {
	switch x := v.(type) {
	case map[string]any:
		for k, item := range x {
			x[k] = convertNumbers(item)
		}
	case []any:
		for i, item := range x {
			x[i] = convertNumbers(item)
		}
	case json.Number:
		text := string(x)
		switch strings.TrimPrefix(text, "-") {
		case nanLiteral:
			return math.NaN()
		case infLiteral:
			if strings.HasPrefix(text, "-") {
				return math.Inf(-1)
			}
			return math.Inf(1)
		}
		f, err := strconv.ParseFloat(text, 64)
		if strings.ContainsAny(text, ".eE") {
			return f // Python's float(): out of range is inf or 0, not an error
		}
		if err != nil {
			return bigInt{}
		}
		return f
	}
	return v
}
