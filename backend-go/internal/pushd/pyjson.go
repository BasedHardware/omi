package pushd

import (
	"errors"
	"math"
	"slices"
	"strconv"
	"strings"
)

// JSONKind is the type of one JSONValue. The set is closed.
type JSONKind uint8

// JSON value kinds.
const (
	JSONNull JSONKind = iota
	JSONString
	JSONInt
	JSONFloat
	JSONBool
	JSONList
	JSONObject
)

// JSONValue is one value encoded the way Python's json.dumps encodes it: ensure_ascii
// strings, repr floats ("1.0", "1e-05") and objects in insertion order unless sorted. Byte
// parity matters because listen and Python readers hash or compare these bytes.
type JSONValue struct {
	kind    JSONKind
	str     string
	num     int64
	flt     float64
	flag    bool
	items   []JSONValue
	members []JSONMember
}

// JSONMember is one key of a JSON object.
type JSONMember struct {
	Key   string
	Value JSONValue
}

// JNull is None.
func JNull() JSONValue { return JSONValue{kind: JSONNull} }

// JStr is a str.
func JStr(s string) JSONValue { return JSONValue{kind: JSONString, str: s} }

// JInt is an int.
func JInt(n int64) JSONValue { return JSONValue{kind: JSONInt, num: n} }

// JFloat is a float.
func JFloat(f float64) JSONValue { return JSONValue{kind: JSONFloat, flt: f} }

// JBool is a bool.
func JBool(b bool) JSONValue { return JSONValue{kind: JSONBool, flag: b} }

// JList is a list.
func JList(v ...JSONValue) JSONValue { return JSONValue{kind: JSONList, items: v} }

// JObject builds an object whose members keep their order unless encoded sorted.
func JObject(m ...JSONMember) JSONValue { return JSONValue{kind: JSONObject, members: m} }

// JOptStr is a string, or null when s is empty: Python's `str | None` fields.
func JOptStr(s string) JSONValue {
	if s == "" {
		return JNull()
	}
	return JStr(s)
}

// ErrNotFinite is json.dumps(allow_nan=False) refusing NaN or an infinity.
var ErrNotFinite = errors.New("pushd: JSON float is not finite")

// JSONStyle selects json.dumps arguments.
type JSONStyle struct {
	// SortKeys is sort_keys=True.
	SortKeys bool
	// Compact is separators=(',', ':'); otherwise the default (', ', ': ').
	Compact bool
}

// Encode renders v like json.dumps(v, ensure_ascii=True, allow_nan=False) with style.
func (v JSONValue) Encode(style JSONStyle) ([]byte, error) {
	var b strings.Builder
	if err := v.write(&b, style); err != nil {
		return nil, err
	}
	return []byte(b.String()), nil
}

func (v JSONValue) write(b *strings.Builder, style JSONStyle) error {
	switch v.kind {
	case JSONNull:
		b.WriteString("null")
	case JSONString:
		b.WriteString(pyString(v.str))
	case JSONInt:
		b.WriteString(strconv.FormatInt(v.num, 10))
	case JSONFloat:
		text, err := PyFloat(v.flt)
		if err != nil {
			return err
		}
		b.WriteString(text)
	case JSONBool:
		b.WriteString(strconv.FormatBool(v.flag))
	case JSONList:
		return v.writeList(b, style)
	case JSONObject:
		return v.writeObject(b, style)
	}
	return nil
}

func (v JSONValue) writeList(b *strings.Builder, style JSONStyle) error {
	b.WriteByte('[')
	for i, item := range v.items {
		if i > 0 {
			b.WriteString(separator(style))
		}
		if err := item.write(b, style); err != nil {
			return err
		}
	}
	b.WriteByte(']')
	return nil
}

func (v JSONValue) writeObject(b *strings.Builder, style JSONStyle) error {
	members := v.members
	if style.SortKeys {
		// Python sorts str keys by code point; UTF-8 byte order is the same order.
		members = slices.Clone(members)
		slices.SortStableFunc(members, func(x, y JSONMember) int { return strings.Compare(x.Key, y.Key) })
	}
	colon := ": "
	if style.Compact {
		colon = ":"
	}
	b.WriteByte('{')
	for i, m := range members {
		if i > 0 {
			b.WriteString(separator(style))
		}
		b.WriteString(pyString(m.Key))
		b.WriteString(colon)
		if err := m.Value.write(b, style); err != nil {
			return err
		}
	}
	b.WriteByte('}')
	return nil
}

func separator(style JSONStyle) string {
	if style.Compact {
		return ","
	}
	return ", "
}

// PyFloat is Python's repr(float): the shortest round-tripping digits, fixed notation
// with a trailing ".0" when the decimal exponent is in (-4, 16], scientific otherwise.
func PyFloat(f float64) (string, error) {
	if math.IsNaN(f) || math.IsInf(f, 0) {
		return "", ErrNotFinite
	}
	if f == 0 {
		if math.Signbit(f) {
			return "-0.0", nil
		}
		return "0.0", nil
	}
	sci := strconv.FormatFloat(f, 'e', -1, 64)
	sign := ""
	if sci[0] == '-' {
		sign, sci = "-", sci[1:]
	}
	mantissa, exponent, _ := strings.Cut(sci, "e")
	digits := strings.Replace(mantissa, ".", "", 1)
	exp, err := strconv.Atoi(exponent)
	if err != nil {
		return "", err
	}
	// Python's decpt: the value is 0.<digits> × 10^decpt.
	decpt := exp + 1
	if decpt > -4 && decpt <= 16 {
		return sign + fixed(digits, decpt), nil
	}
	out := digits[:1]
	if len(digits) > 1 {
		out += "." + digits[1:]
	}
	expSign := "+"
	if exp < 0 {
		expSign, exp = "-", -exp
	}
	return sign + out + "e" + expSign + leftPad(strconv.Itoa(exp)), nil
}

func fixed(digits string, decpt int) string {
	switch {
	case decpt <= 0:
		return "0." + strings.Repeat("0", -decpt) + digits
	case decpt >= len(digits):
		return digits + strings.Repeat("0", decpt-len(digits)) + ".0"
	default:
		return digits[:decpt] + "." + digits[decpt:]
	}
}

func leftPad(exp string) string {
	if len(exp) < 2 {
		return "0" + exp
	}
	return exp
}

// PyStr is Python's str() of a metadata value, used where Python stringifies a dict for GCS
// object metadata.
func (v JSONValue) PyStr() (string, error) {
	switch v.kind {
	case JSONString:
		return v.str, nil
	case JSONInt:
		return strconv.FormatInt(v.num, 10), nil
	case JSONFloat:
		return PyFloat(v.flt)
	case JSONBool:
		if v.flag {
			return "True", nil
		}
		return "False", nil
	case JSONNull, JSONList, JSONObject:
	}
	return "", errors.New("pushd: no metadata string for this JSON kind")
}

// IsNull reports whether v is JSON null (Python None).
func (v JSONValue) IsNull() bool { return v.kind == JSONNull }

// PyFloorDiv is CPython's float floor division a // b for b != 0, including its rounding
// correction, so a computed hour bucket matches Python's exactly.
func PyFloorDiv(a, b float64) float64 {
	mod := math.Mod(a, b)
	div := (a - mod) / b
	if mod != 0 && (b < 0) != (mod < 0) {
		div--
	}
	if div == 0 {
		return math.Copysign(0, a/b)
	}
	floor := math.Floor(div)
	if div-floor > 0.5 {
		floor++
	}
	return floor
}
