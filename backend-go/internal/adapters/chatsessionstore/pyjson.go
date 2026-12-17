package chatsessionstore

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"slices"
	"strconv"
	"strings"
	"unicode/utf16"
)

// pyObject is a JSON object in Python dict order: json.loads keeps a key where it first
// appeared and its last value.
type pyObject struct {
	keys   []string
	values map[string]any
}

func (o *pyObject) get(key string) any { return o.values[key] }

func (o *pyObject) set(key string, value any) {
	if _, ok := o.values[key]; !ok {
		o.keys = append(o.keys, key)
	}
	o.values[key] = value
}

func (o *pyObject) remove(key string) {
	if _, ok := o.values[key]; ok {
		delete(o.values, key)
		o.keys = slices.DeleteFunc(o.keys, func(k string) bool { return k == key })
	}
}

// parsePyJSON decodes one JSON value with numbers as written. It refuses what json.loads
// would too, and also NaN and Infinity, which json.loads accepts: such metadata is left as
// stored, as it is when Python's parse fails.
func parsePyJSON(text string) (any, bool) {
	d := json.NewDecoder(strings.NewReader(text))
	d.UseNumber()
	value, err := decodePyValue(d)
	if err != nil {
		return nil, false
	}
	// json.loads refuses anything but whitespace after the value.
	if _, err = d.Token(); !errors.Is(err, io.EOF) {
		return nil, false
	}
	return value, true
}

func decodePyValue(d *json.Decoder) (any, error) {
	tok, err := d.Token()
	if err != nil {
		return nil, err
	}
	switch tok {
	case json.Delim('{'):
		return decodePyObject(d)
	case json.Delim('['):
		return decodePyList(d)
	}
	if delim, ok := tok.(json.Delim); ok {
		return nil, fmt.Errorf("unexpected %v", delim)
	}
	return tok, nil
}

func decodePyObject(d *json.Decoder) (*pyObject, error) {
	obj := &pyObject{values: map[string]any{}}
	for d.More() {
		keyTok, err := d.Token()
		if err != nil {
			return nil, err
		}
		key, ok := keyTok.(string)
		if !ok {
			return nil, fmt.Errorf("object key %v", keyTok)
		}
		value, err := decodePyValue(d)
		if err != nil {
			return nil, err
		}
		obj.set(key, value)
	}
	_, err := d.Token()
	return obj, err
}

func decodePyList(d *json.Decoder) ([]any, error) {
	list := []any{}
	for d.More() {
		value, err := decodePyValue(d)
		if err != nil {
			return nil, err
		}
		list = append(list, value)
	}
	_, err := d.Token()
	return list, err
}

// dumpPyJSON is json.dumps with its defaults: ", " and ": " separators, ASCII only.
func dumpPyJSON(value any) string {
	var b bytes.Buffer
	writePyJSON(&b, value)
	return b.String()
}

func writePyJSON(b *bytes.Buffer, value any) {
	switch v := value.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		b.WriteString(strconv.FormatBool(v))
	case string:
		writePyString(b, v)
	case json.Number:
		b.WriteString(pyNumber(v))
	case []any:
		b.WriteByte('[')
		for i, item := range v {
			if i > 0 {
				b.WriteString(", ")
			}
			writePyJSON(b, item)
		}
		b.WriteByte(']')
	case *pyObject:
		b.WriteByte('{')
		for i, key := range v.keys {
			if i > 0 {
				b.WriteString(", ")
			}
			writePyString(b, key)
			b.WriteString(": ")
			writePyJSON(b, v.values[key])
		}
		b.WriteByte('}')
	}
}

// pyNumber renders a JSON number as Python re-dumps it: an integer literal keeps its digits,
// anything else becomes a float and prints as repr(float).
func pyNumber(n json.Number) string {
	text := n.String()
	if !strings.ContainsAny(text, ".eE") {
		if strings.TrimLeft(text, "-0") == "" {
			return "0"
		}
		return text
	}
	f, err := strconv.ParseFloat(text, 64)
	if err != nil && !math.IsInf(f, 0) {
		return text
	}
	return pyFloatRepr(f)
}

// pyFloatRepr is repr(float): the shortest round trip, in exponent form outside 1e-4..1e16.
func pyFloatRepr(f float64) string {
	switch {
	case math.IsInf(f, 1):
		return "Infinity"
	case math.IsInf(f, -1):
		return "-Infinity"
	case math.IsNaN(f):
		return "NaN"
	}
	exp := strconv.FormatFloat(f, 'e', -1, 64)
	mantissa, power, _ := strings.Cut(exp, "e")
	p, err := strconv.Atoi(power)
	if err == nil && f != 0 && (p < -4 || p >= 16) {
		return mantissa + "e" + power[:1] + fmt.Sprintf("%02d", abs(p))
	}
	fixed := strconv.FormatFloat(f, 'f', -1, 64)
	if !strings.Contains(fixed, ".") {
		fixed += ".0"
	}
	return fixed
}

func abs(n int) int {
	if n < 0 {
		return -n
	}
	return n
}

func writePyString(b *bytes.Buffer, s string) {
	b.WriteByte('"')
	for _, r := range s {
		switch r {
		case '"':
			b.WriteString(`\"`)
		case '\\':
			b.WriteString(`\\`)
		case '\n':
			b.WriteString(`\n`)
		case '\r':
			b.WriteString(`\r`)
		case '\t':
			b.WriteString(`\t`)
		case '\b':
			b.WriteString(`\b`)
		case '\f':
			b.WriteString(`\f`)
		default:
			switch {
			case r < 0x20 || r >= 0x7f && r <= 0xffff:
				fmt.Fprintf(b, `\u%04x`, r)
			case r > 0xffff:
				hi, lo := utf16.EncodeRune(r)
				fmt.Fprintf(b, `\u%04x\u%04x`, hi, lo)
			default:
				b.WriteRune(r)
			}
		}
	}
	b.WriteByte('"')
}
