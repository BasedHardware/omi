package rowprep

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf16"
)

// JSON, integer and comparison helpers with Python's semantics; see pyvalue.go.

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
		b.WriteString(strconv.FormatInt(d, 10))
	}
	out := strings.TrimLeft(b.String(), "0")
	if out == "" {
		out = "0"
	}
	return out, true
}

// digitValue is unicodedata.decimal(r): Unicode lays every decimal digit run out from 0 to 9.
func digitValue(r rune) (int64, bool) {
	c := int64(r)
	for _, rng := range unicode.Nd.R16 {
		if lo, hi := int64(rng.Lo), int64(rng.Hi); c >= lo && c <= hi {
			return (c - lo) % 10, true
		}
	}
	for _, rng := range unicode.Nd.R32 {
		if lo, hi := int64(rng.Lo), int64(rng.Hi); c >= lo && c <= hi {
			return (c - lo) % 10, true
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
