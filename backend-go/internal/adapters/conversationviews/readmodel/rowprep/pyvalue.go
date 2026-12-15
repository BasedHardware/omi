package rowprep

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"maps"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode"
	"unicode/utf16"
	"unicode/utf8"
)

// The helpers below give Go values Python's meaning, because Python is the specification:
// truthiness, ==, str(), str.strip and str.split, and the TypeError Python raises on an
// unhashable dict key or a value that cannot be iterated. Values are the types docstore
// decodes: nil, bool, int64, float64, string, []byte, time.Time, []any and map[string]any.

// errPython stands for an exception Python raises where Go cannot go on. The row then reads
// as an error, as the Python route answers 500.
var errPython = errors.New("rowprep: python raises here")

// truthy is Python's bool(value).
func truthy(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case int64:
		return x != 0
	case int:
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
	default:
		return true
	}
}

// number returns a value Python compares as a number (bool included) as a float64.
func number(v any) (float64, bool) {
	switch x := v.(type) {
	case bool:
		if x {
			return 1, true
		}
		return 0, true
	case int64:
		return float64(x), true
	case int:
		return float64(x), true
	case float64:
		return x, true
	default:
		return 0, false
	}
}

// integer returns a value whose Python type is exactly int (not bool, not float).
func integer(v any) (int64, bool) {
	switch x := v.(type) {
	case int64:
		return x, true
	case int:
		return int64(x), true
	default:
		return 0, false
	}
}

// realNumber is isinstance(v, (int, float)) and not isinstance(v, bool).
func realNumber(v any) (float64, bool) {
	if _, isBool := v.(bool); isBool {
		return 0, false
	}
	return number(v)
}

// equal is Python's a == b over decoded values.
func equal(a, b any) bool {
	if x, ok := number(a); ok {
		y, ok := number(b)
		return ok && x == y
	}
	switch x := a.(type) {
	case nil:
		return b == nil
	case string:
		y, ok := b.(string)
		return ok && x == y
	case []byte:
		y, ok := b.([]byte)
		return ok && string(x) == string(y)
	case time.Time:
		y, ok := b.(time.Time)
		return ok && micros(x).Equal(micros(y))
	case []any:
		y, ok := b.([]any)
		if !ok || len(x) != len(y) {
			return false
		}
		for i := range x {
			if !equal(x[i], y[i]) {
				return false
			}
		}
		return true
	case map[string]any:
		y, ok := b.(map[string]any)
		if !ok || len(x) != len(y) {
			return false
		}
		for k, v := range x {
			w, present := y[k]
			if !present || !equal(v, w) {
				return false
			}
		}
		return true
	default:
		return false
	}
}

// hashable is false where Python raises TypeError on a set or dict lookup.
func hashable(v any) bool {
	switch v.(type) {
	case []any, map[string]any:
		return false
	default:
		return true
	}
}

// micros drops what a Python datetime cannot hold: comparison and arithmetic run on microseconds.
func micros(t time.Time) time.Time { return t.Truncate(time.Microsecond) }

// deepCopy is copy.deepcopy over decoded values. A copied Firestore DatetimeWithNanoseconds
// keeps only its microseconds, so a copied time is cut to microseconds too.
func deepCopy(v any) any {
	switch x := v.(type) {
	case time.Time:
		return micros(x)
	case map[string]any:
		return copyMap(x)
	case []any:
		out := make([]any, len(x))
		for i, item := range x {
			out[i] = deepCopy(item)
		}
		return out
	case []byte:
		return append([]byte(nil), x...)
	default:
		return v
	}
}

func copyMap(m map[string]any) map[string]any {
	out := make(map[string]any, len(m))
	for k, v := range m {
		out[k] = deepCopy(v)
	}
	return out
}

// pyStr is Python's str(value) for the scalar values stored rows hold.
func pyStr(v any) string {
	switch x := v.(type) {
	case nil:
		return "None"
	case string:
		return x
	case bool:
		if x {
			return "True"
		}
		return "False"
	case int64:
		return strconv.FormatInt(x, 10)
	case int:
		return strconv.Itoa(x)
	case float64:
		return pyFloat(x)
	default:
		return pyRepr(v)
	}
}

// pyFloat is Python's repr of a float: shortest round-trip digits, always with a point or exponent.
func pyFloat(f float64) string {
	switch {
	case math.IsNaN(f):
		return "nan"
	case math.IsInf(f, 1):
		return "inf"
	case math.IsInf(f, -1):
		return "-inf"
	}
	abs := math.Abs(f)
	if abs != 0 && (abs < 1e-4 || abs >= 1e16) {
		s := strconv.FormatFloat(f, 'e', -1, 64)
		mantissa, exp, _ := strings.Cut(s, "e")
		sign := exp[:1]
		digits := strings.TrimLeft(exp[1:], "0")
		if len(digits) < 2 {
			digits = strings.Repeat("0", 2-len(digits)) + digits
		}
		return mantissa + "e" + sign + digits
	}
	s := strconv.FormatFloat(f, 'f', -1, 64)
	if !strings.Contains(s, ".") {
		s += ".0"
	}
	return s
}

// pyRepr renders containers the way Python's str() does, for the rare value no test reaches.
func pyRepr(v any) string {
	switch x := v.(type) {
	case string:
		return "'" + x + "'"
	case []any:
		parts := make([]string, len(x))
		for i, item := range x {
			parts[i] = pyRepr(item)
		}
		return "[" + strings.Join(parts, ", ") + "]"
	case map[string]any:
		parts := make([]string, 0, len(x))
		for _, k := range sortedKeys(x) {
			parts = append(parts, "'"+k+"': "+pyRepr(x[k]))
		}
		return "{" + strings.Join(parts, ", ") + "}"
	case time.Time:
		return x.UTC().Format("2006-01-02 15:04:05.999999") + "+00:00"
	case []byte:
		return "b'" + string(x) + "'"
	default:
		return pyStr(v)
	}
}

func sortedKeys(m map[string]any) []string { return slices.Sorted(maps.Keys(m)) }

// isSpace is str.isspace for one character: Unicode white space plus the four separators
// U+001C..U+001F Python also counts.
func isSpace(r rune) bool { return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f) }

// strip is Python's str.strip().
func strip(s string) string { return strings.TrimFunc(s, isSpace) }

// fields is Python's str.split().
func fields(s string) []string { return strings.FieldsFunc(s, isSpace) }

// runes is len(s) in Python: code points.
func runes(s string) int { return utf8.RuneCountInString(s) }

// prefix is s[:n] in Python.
func prefix(s string, n int) string {
	i := 0
	for pos := range s {
		if i == n {
			return s[:pos]
		}
		i++
	}
	return s
}

// iterate is `for item in value` over a decoded value: a list's items, a string's characters,
// a bytes value's integers, a map's keys. Anything else raises TypeError in Python.
func iterate(v any) ([]any, error) {
	switch x := v.(type) {
	case []any:
		return x, nil
	case string:
		out := make([]any, 0, len(x))
		for _, r := range x {
			out = append(out, string(r))
		}
		return out, nil
	case []byte:
		out := make([]any, len(x))
		for i, b := range x {
			out[i] = int64(b)
		}
		return out, nil
	case map[string]any:
		out := make([]any, 0, len(x))
		for _, k := range sortedKeys(x) {
			out = append(out, k)
		}
		return out, nil
	default:
		return nil, errPython
	}
}

// orEmpty is `value or []` before iteration.
func orEmpty(v any) ([]any, error) {
	if !truthy(v) {
		return nil, nil
	}
	return iterate(v)
}

// mapping is `value or {}` followed by a dict method: a truthy non-dict raises AttributeError.
func mapping(v any) (map[string]any, error) {
	if !truthy(v) {
		return map[string]any{}, nil
	}
	m, ok := v.(map[string]any)
	if !ok {
		return nil, errPython
	}
	return m, nil
}

// decodeJSON is json.loads: an integer literal decodes to int64 and any other number to float64,
// so a value keeps the Python type a later check reads.
func decodeJSON(raw []byte) (any, error) {
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	var v any
	if err := dec.Decode(&v); err != nil {
		return nil, fmt.Errorf("rowprep: json: %w", err)
	}
	if _, err := dec.Token(); !errors.Is(err, io.EOF) {
		return nil, fmt.Errorf("rowprep: json: trailing data: %w", errPython)
	}
	return pythonNumbers(v), nil
}

func pythonNumbers(v any) any {
	switch x := v.(type) {
	case json.Number:
		if !strings.ContainsAny(x.String(), ".eE") {
			if i, err := x.Int64(); err == nil {
				return i
			}
		}
		f, err := x.Float64()
		if err != nil {
			return math.Inf(1)
		}
		return f
	case []any:
		for i, item := range x {
			x[i] = pythonNumbers(item)
		}
		return x
	case map[string]any:
		for k, item := range x {
			x[k] = pythonNumbers(item)
		}
		return x
	default:
		return v
	}
}

// jsonString is json.dumps(s) with Python's default ensure_ascii: everything outside printable
// ASCII is escaped, astral characters as a surrogate pair.
func jsonString(s string) string {
	var b strings.Builder
	b.WriteByte('"')
	for _, r := range s {
		switch {
		case r == '"' || r == '\\':
			b.WriteByte('\\')
			b.WriteRune(r)
		case r == '\n':
			b.WriteString(`\n`)
		case r == '\r':
			b.WriteString(`\r`)
		case r == '\t':
			b.WriteString(`\t`)
		case r == '\b':
			b.WriteString(`\b`)
		case r == '\f':
			b.WriteString(`\f`)
		case r >= ' ' && r <= '~':
			b.WriteRune(r)
		case r > 0xffff:
			hi, lo := utf16.EncodeRune(r)
			fmt.Fprintf(&b, `\u%04x\u%04x`, hi, lo)
		default:
			fmt.Fprintf(&b, `\u%04x`, r)
		}
	}
	b.WriteByte('"')
	return b.String()
}

// integral is the int key a value hashes equal to in a dict keyed by int: an int, a bool, or a
// float with an integral value.
func integral(v any) (int64, bool) {
	n, ok := number(v)
	if !ok || n != math.Trunc(n) || math.Abs(n) > 1<<62 {
		return 0, false
	}
	return int64(n), true
}

// intOrBool is isinstance(v, int), which includes bool.
func intOrBool(v any) (int64, bool) {
	if b, ok := v.(bool); ok {
		if b {
			return 1, true
		}
		return 0, true
	}
	return integer(v)
}

// parseInt is int(s) for a str: surrounding white space, a sign, Unicode decimal digits and
// single underscores between digits.
func parseInt(s string) (int64, bool) {
	s = strip(s)
	negative := strings.HasPrefix(s, "-")
	if negative || strings.HasPrefix(s, "+") {
		s = s[1:]
	}
	if strings.HasPrefix(s, "_") || strings.HasSuffix(s, "_") || strings.Contains(s, "__") {
		return 0, false
	}
	digits, ok := decimalDigits(strings.ReplaceAll(s, "_", ""))
	if !ok || len(s) == 0 {
		return 0, false
	}
	n, err := strconv.ParseInt(digits, 10, 64)
	if err != nil {
		return 0, false
	}
	if negative {
		n = -n
	}
	return n, true
}

// decimalDigits reads a run of Unicode decimal digits (Python's \d and int()) as an ASCII
// decimal without leading zeros.
func decimalDigits(s string) (string, bool) {
	if s == "" {
		return "", false
	}
	var b strings.Builder
	for _, r := range s {
		d, ok := digitValue(r)
		if !ok {
			return "", false
		}
		b.WriteString(strconv.Itoa(d))
	}
	out := strings.TrimLeft(b.String(), "0")
	if out == "" {
		out = "0"
	}
	return out, true
}

// digitValue is unicodedata.decimal(r): Unicode lays every decimal digit run out from 0 to 9.
func digitValue(r rune) (int, bool) {
	for _, rng := range unicode.Nd.R16 {
		if lo, hi := rune(rng.Lo), rune(rng.Hi); r >= lo && r <= hi {
			return int(r-lo) % 10, true
		}
	}
	for _, rng := range unicode.Nd.R32 {
		if lo, hi := rune(rng.Lo), rune(rng.Hi); r >= lo && r <= hi {
			return int(r-lo) % 10, true
		}
	}
	return 0, false
}

// ordering is the outcome of a Python comparison; unordered is a NaN on either side.
type ordering struct{ cmp, ordered int }

func (o ordering) gt() bool { return o.ordered == 1 && o.cmp > 0 }
func (o ordering) ge() bool { return o.ordered == 1 && o.cmp >= 0 }
func (o ordering) le() bool { return o.ordered == 1 && o.cmp <= 0 }

// compare orders two values as Python's <, > and >= do, raising TypeError for values of kinds
// Python does not order against each other (None included).
func compare(a, b any) (ordering, error) {
	if x, ok := number(a); ok {
		y, ok := number(b)
		if !ok {
			return ordering{}, fmt.Errorf("rowprep: compare %T with %T: %w", a, b, errPython)
		}
		if math.IsNaN(x) || math.IsNaN(y) {
			return ordering{}, nil
		}
		switch {
		case x < y:
			return ordering{-1, 1}, nil
		case x > y:
			return ordering{1, 1}, nil
		}
		return ordering{0, 1}, nil
	}
	x, isString := a.(string)
	y, bothStrings := b.(string)
	if !isString || !bothStrings {
		return ordering{}, fmt.Errorf("rowprep: compare %T with %T: %w", a, b, errPython)
	}
	return ordering{strings.Compare(x, y), 1}, nil
}

// compactJSON is json.dumps(v, separators=(',', ':')) for the scalar values a stored key holds.
// Maps keep sorted key order, where Python would keep insertion order.
func compactJSON(v any) (string, error) {
	switch x := v.(type) {
	case nil:
		return "null", nil
	case bool:
		if x {
			return "true", nil
		}
		return "false", nil
	case int64, int:
		return pyStr(x), nil
	case float64:
		switch {
		case math.IsNaN(x):
			return "NaN", nil
		case math.IsInf(x, 1):
			return "Infinity", nil
		case math.IsInf(x, -1):
			return "-Infinity", nil
		}
		return pyFloat(x), nil
	case string:
		return jsonString(x), nil
	case []any:
		parts := make([]string, len(x))
		for i, item := range x {
			s, err := compactJSON(item)
			if err != nil {
				return "", err
			}
			parts[i] = s
		}
		return "[" + strings.Join(parts, ",") + "]", nil
	case map[string]any:
		parts := make([]string, 0, len(x))
		for _, k := range sortedKeys(x) {
			s, err := compactJSON(x[k])
			if err != nil {
				return "", err
			}
			parts = append(parts, jsonString(k)+":"+s)
		}
		return "{" + strings.Join(parts, ",") + "}", nil
	}
	return "", fmt.Errorf("rowprep: %T is not JSON serializable: %w", v, errPython)
}
