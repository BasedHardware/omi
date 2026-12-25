// Package rules holds the LLM gateway's decisions as pure functions: who may call, what a
// request id is, how a keyed operation moves between states, what an error looks like on the
// wire, and how a provider's usage becomes a ledger record. Nothing here does I/O.
package rules

import (
	"bytes"
	"encoding/json"
	"errors"
	"math"
	"sort"
	"strconv"
	"strings"
	"unicode/utf8"
)

// Kind is the type of a JSON value.
type Kind uint8

// The JSON kinds. The zero Kind is "absent", so a missing member is distinct from null.
const (
	KindNull Kind = iota + 1
	KindBool
	KindNumber
	KindString
	KindArray
	KindObject
)

// Value is a JSON value that keeps object members in the order they were written. Python's
// gateway re-serialises provider bodies and hashes request bodies in dict order, so a Go map
// would lose information both runtimes depend on.
type Value struct {
	Kind Kind
	Bool bool
	// Num is the number as written, for example "1e3". Kept as text so an integer of any
	// size survives and a float is formatted once, at the edge.
	Num string
	Str string
	Arr []Value
	Obj []Member
}

// Member is one key of an object.
type Member struct {
	Key string
	Val Value
}

// ErrJSON means the bytes are not a JSON document the gateway accepts.
var ErrJSON = errors.New("rules: invalid JSON")

// maxDepth bounds nesting. Python fails on deep nesting with a RecursionError near its
// interpreter limit; the exact depth is not a contract, only that deep input is refused.
const maxDepth = 512

// maxIntDigits is CPython's limit on converting a decimal string to an int.
const maxIntDigits = 4300

// ParseJSON reads one JSON document. A duplicate key keeps its first position and its last
// value, as a Python dict does.
func ParseJSON(raw []byte) (Value, error) {
	raw = bytes.TrimPrefix(raw, []byte("\xef\xbb\xbf"))
	if !utf8.Valid(raw) || !json.Valid(raw) {
		return Value{}, ErrJSON
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	return readValue(dec, 0)
}

func readValue(dec *json.Decoder, depth int) (Value, error) {
	if depth > maxDepth {
		return Value{}, ErrJSON
	}
	token, err := dec.Token()
	if err != nil {
		return Value{}, ErrJSON
	}
	switch typed := token.(type) {
	case nil:
		return Value{Kind: KindNull}, nil
	case bool:
		return Value{Kind: KindBool, Bool: typed}, nil
	case json.Number:
		return readNumber(string(typed))
	case string:
		return Value{Kind: KindString, Str: typed}, nil
	case json.Delim:
		if typed == '[' {
			return readArray(dec, depth)
		}
		return readObject(dec, depth)
	}
	return Value{}, ErrJSON
}

func readNumber(literal string) (Value, error) {
	if !strings.ContainsAny(literal, ".eE") && len(strings.TrimPrefix(literal, "-")) > maxIntDigits {
		return Value{}, ErrJSON
	}
	return Value{Kind: KindNumber, Num: literal}, nil
}

func readArray(dec *json.Decoder, depth int) (Value, error) {
	out := Value{Kind: KindArray, Arr: []Value{}}
	for dec.More() {
		item, err := readValue(dec, depth+1)
		if err != nil {
			return Value{}, err
		}
		out.Arr = append(out.Arr, item)
	}
	if _, err := dec.Token(); err != nil {
		return Value{}, ErrJSON
	}
	return out, nil
}

func readObject(dec *json.Decoder, depth int) (Value, error) {
	out := Value{Kind: KindObject, Obj: []Member{}}
	index := map[string]int{}
	for dec.More() {
		token, err := dec.Token()
		if err != nil {
			return Value{}, ErrJSON
		}
		key, ok := token.(string)
		if !ok {
			return Value{}, ErrJSON
		}
		item, err := readValue(dec, depth+1)
		if err != nil {
			return Value{}, err
		}
		if at, seen := index[key]; seen {
			out.Obj[at].Val = item
			continue
		}
		index[key] = len(out.Obj)
		out.Obj = append(out.Obj, Member{Key: key, Val: item})
	}
	if _, err := dec.Token(); err != nil {
		return Value{}, ErrJSON
	}
	return out, nil
}

// Get returns the member named key of an object. The second result is false when v is not
// an object or has no such member.
func (v Value) Get(key string) (Value, bool) {
	if v.Kind != KindObject {
		return Value{}, false
	}
	for _, member := range v.Obj {
		if member.Key == key {
			return member.Val, true
		}
	}
	return Value{}, false
}

// With returns a copy of an object with key set to val, in place when the key exists and
// appended otherwise.
func (v Value) With(key string, val Value) Value {
	out := Value{Kind: KindObject, Obj: make([]Member, 0, len(v.Obj)+1)}
	replaced := false
	for _, member := range v.Obj {
		if member.Key == key {
			member.Val = val
			replaced = true
		}
		out.Obj = append(out.Obj, member)
	}
	if !replaced {
		out.Obj = append(out.Obj, Member{Key: key, Val: val})
	}
	return out
}

// String builds a string value.
func String(s string) Value { return Value{Kind: KindString, Str: s} }

// Int builds an integer value.
func Int(n int64) Value { return Value{Kind: KindNumber, Num: strconv.FormatInt(n, 10)} }

// Null is the JSON null.
func Null() Value { return Value{Kind: KindNull} }

// Text returns a string value's text.
func (v Value) Text() (string, bool) { return v.Str, v.Kind == KindString }

// IntValue returns the value as a Python int would compare: a number written without a
// fraction or exponent. A boolean is not an int here, where Python's isinstance check
// excludes it explicitly.
func (v Value) IntValue() (int64, bool) {
	if v.Kind != KindNumber || strings.ContainsAny(v.Num, ".eE") {
		return 0, false
	}
	n, err := strconv.ParseInt(v.Num, 10, 64)
	return n, err == nil
}

// Format selects how Encode writes.
type Format struct {
	// SortKeys orders object members by key, as json.dumps(sort_keys=True).
	SortKeys bool
	// ASCII escapes every non-ASCII character, as json.dumps does by default. Off, text is
	// written as UTF-8, as Starlette's JSONResponse does.
	ASCII bool
}

// Encode writes v the way Python's json.dumps(separators=(",", ":"), allow_nan=False)
// writes the value json.loads produced: same key order, same number formatting, same escapes.
// It fails for a number Python would read as infinity.
func Encode(v Value, f Format) ([]byte, error) {
	var out bytes.Buffer
	if err := encode(&out, v, f); err != nil {
		return nil, err
	}
	return out.Bytes(), nil
}

func encode(out *bytes.Buffer, v Value, f Format) error {
	switch v.Kind {
	case KindNull:
		out.WriteString("null")
	case KindBool:
		out.WriteString(strconv.FormatBool(v.Bool))
	case KindNumber:
		text, err := pythonNumber(v.Num)
		if err != nil {
			return err
		}
		out.WriteString(text)
	case KindString:
		writeString(out, v.Str, f.ASCII)
	case KindArray:
		return encodeArray(out, v, f)
	case KindObject:
		return encodeObject(out, v, f)
	default:
		return ErrJSON
	}
	return nil
}

func encodeArray(out *bytes.Buffer, v Value, f Format) error {
	out.WriteByte('[')
	for i, item := range v.Arr {
		if i > 0 {
			out.WriteByte(',')
		}
		if err := encode(out, item, f); err != nil {
			return err
		}
	}
	out.WriteByte(']')
	return nil
}

func encodeObject(out *bytes.Buffer, v Value, f Format) error {
	members := v.Obj
	if f.SortKeys {
		members = append([]Member(nil), members...)
		sort.SliceStable(members, func(i, j int) bool { return members[i].Key < members[j].Key })
	}
	out.WriteByte('{')
	for i, member := range members {
		if i > 0 {
			out.WriteByte(',')
		}
		writeString(out, member.Key, f.ASCII)
		out.WriteByte(':')
		if err := encode(out, member.Val, f); err != nil {
			return err
		}
	}
	out.WriteByte('}')
	return nil
}

// pythonNumber formats a JSON number literal as Python prints the value it parses to: an
// integer literal is an int and prints as written; anything else is a float and prints as
// repr(float).
func pythonNumber(literal string) (string, error) {
	if !strings.ContainsAny(literal, ".eE") {
		if literal == "-0" {
			return "0", nil
		}
		return literal, nil
	}
	parsed, err := strconv.ParseFloat(literal, 64)
	if math.IsInf(parsed, 0) || math.IsNaN(parsed) {
		return "", ErrJSON
	}
	if err != nil && !errors.Is(err, strconv.ErrRange) {
		return "", ErrJSON
	}
	return PythonFloat(parsed), nil
}

// PythonFloat is repr(float): the shortest digits that round-trip, in fixed notation while
// the decimal point sits within sixteen digits and in exponent notation otherwise.
func PythonFloat(f float64) string {
	if f == 0 {
		if math.Signbit(f) {
			return "-0.0"
		}
		return "0.0"
	}
	sign := ""
	if f < 0 {
		sign, f = "-", -f
	}
	mantissa, exponent, _ := strings.Cut(strconv.FormatFloat(f, 'e', -1, 64), "e")
	digits := strings.Replace(mantissa, ".", "", 1)
	power, err := strconv.Atoi(exponent)
	if err != nil {
		return sign + mantissa
	}
	point := power + 1
	switch {
	case point <= -4 || point > 16:
		return sign + exponentForm(digits, point-1)
	case point <= 0:
		return sign + "0." + strings.Repeat("0", -point) + digits
	case point >= len(digits):
		return sign + digits + strings.Repeat("0", point-len(digits)) + ".0"
	default:
		return sign + digits[:point] + "." + digits[point:]
	}
}

func exponentForm(digits string, power int) string {
	text := digits[:1]
	if len(digits) > 1 {
		text += "." + digits[1:]
	}
	mark := "+"
	if power < 0 {
		mark, power = "-", -power
	}
	exponent := strconv.Itoa(power)
	if len(exponent) < 2 {
		exponent = "0" + exponent
	}
	return text + "e" + mark + exponent
}

const hexDigits = "0123456789abcdef"

func writeString(out *bytes.Buffer, s string, ascii bool) {
	out.WriteByte('"')
	for _, r := range s {
		switch {
		case r == '"':
			out.WriteString(`\"`)
		case r == '\\':
			out.WriteString(`\\`)
		case r == '\n':
			out.WriteString(`\n`)
		case r == '\r':
			out.WriteString(`\r`)
		case r == '\t':
			out.WriteString(`\t`)
		case r == '\b':
			out.WriteString(`\b`)
		case r == '\f':
			out.WriteString(`\f`)
		case r < 0x20:
			writeEscape(out, r)
		case r < 0x7f || !ascii:
			// In ASCII mode Python escapes everything outside space..tilde, DEL included.
			out.WriteRune(r)
		case r >= 0x10000:
			// A character outside the basic plane is written as its surrogate pair.
			r -= 0x10000
			writeEscape(out, 0xd800+(r>>10))
			writeEscape(out, 0xdc00+(r&0x3ff))
		default:
			writeEscape(out, r)
		}
	}
	out.WriteByte('"')
}

// writeEscape writes one UTF-16 code unit as \uXXXX. unit is below 0x10000.
func writeEscape(out *bytes.Buffer, unit rune) {
	out.WriteString(`\u`)
	out.WriteByte(hexDigits[unit>>12&0xf])
	out.WriteByte(hexDigits[unit>>8&0xf])
	out.WriteByte(hexDigits[unit>>4&0xf])
	out.WriteByte(hexDigits[unit&0xf])
}
