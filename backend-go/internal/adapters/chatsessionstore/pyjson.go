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

	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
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
		pyvalue.WriteString(b, v)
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
			pyvalue.WriteString(b, key)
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
	return pyvalue.Float(f)
}
