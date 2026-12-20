package convwire

import (
	"fmt"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// jobj is a serialized dict in Python's key order.
type jobj struct {
	keys []string
	vals map[string]any
}

func newJobj() *jobj { return &jobj{vals: map[string]any{}} }

func newJobjSize(n int) *jobj {
	return &jobj{keys: make([]string, 0, n), vals: make(map[string]any, n)}
}

func (o *jobj) get(key string) any { return o.vals[key] }

func (o *jobj) has(key string) bool {
	_, ok := o.vals[key]
	return ok
}

func (o *jobj) put(key string, v any) {
	if !o.has(key) {
		o.keys = append(o.keys, key)
	}
	o.vals[key] = v
}

func (o *jobj) pop(key string) {
	if !o.has(key) {
		return
	}
	delete(o.vals, key)
	for i, k := range o.keys {
		if k == key {
			o.keys = append(o.keys[:i], o.keys[i+1:]...)
			return
		}
	}
}

// jnum is a number already written as its JSON text.
type jnum string

func serializeModel(o *obj) (*jobj, error) {
	out := newJobjSize(len(o.m.fields))
	for i := range o.m.fields {
		f := &o.m.fields[i]
		if f.exclude {
			continue
		}
		v, err := serialize(o.vals[f.name])
		if err != nil {
			return nil, fmt.Errorf("%s.%s: %w", o.m.name, f.name, err)
		}
		out.put(f.name, serializeField(o.m.name, f.name, v))
	}
	return out, serializeHook(o, out)
}

// serialize turns a validated value into the JSON tree: nil, bool, string, jnum, *jobj, []any.
func serialize(v any) (any, error) {
	switch x := v.(type) {
	case nil, bool:
		return x, nil
	case string:
		if !utf8.ValidString(x) {
			return nil, unproven("string is not UTF-8")
		}
		return x, nil
	case int64:
		return jnum(fmt.Sprint(x)), nil
	case int:
		return jnum(fmt.Sprint(x)), nil
	case float64:
		if text, ok := formatFloat(x); ok {
			return jnum(text), nil
		}
		return none(), nil // ser_json_inf_nan='null'

	case time.Time:
		p, err := awareTime(x)
		if err != nil {
			return nil, err
		}
		return p.format(), nil
	case pyTime:
		return x.format(), nil
	case []byte:
		if !utf8.Valid(x) {
			return nil, invalid("bytes are not UTF-8")
		}
		return string(x), nil
	case *obj:
		return serializeModel(x)
	case map[string]any:
		return serializeMap(x)
	case []any:
		out := make([]any, len(x))
		for i, item := range x {
			s, err := serialize(item)
			if err != nil {
				return nil, err
			}
			out[i] = s
		}
		return out, nil
	case *jobj, jnum:
		return x, nil
	}
	return nil, unproven("serialize %T", v)
}

// serializeMap writes a Go map. Go maps carry no order, so keys are sorted; Python keeps the
// stored order, which docstore does not report. The parity check canonicalizes key order.
func serializeMap(m map[string]any) (*jobj, error) {
	out := newJobj()
	keys := make([]string, 0, len(m))
	for key := range m {
		keys = append(keys, key)
	}
	slices.Sort(keys)
	for _, key := range keys {
		s, err := serialize(m[key])
		if err != nil {
			return nil, err
		}
		out.put(key, s)
	}
	return out, nil
}

func writeJSON(b *strings.Builder, v any) error {
	switch x := v.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		b.WriteString(strconv.FormatBool(x))
	case string:
		writeString(b, x)
	case jnum:
		b.WriteString(string(x))
	case *jobj:
		return writeObject(b, x)
	case []any:
		b.WriteByte('[')
		for i, item := range x {
			if i > 0 {
				b.WriteByte(',')
			}
			if err := writeJSON(b, item); err != nil {
				return err
			}
		}
		b.WriteByte(']')
	default:
		return unproven("write %T", v)
	}
	return nil
}

func writeObject(b *strings.Builder, o *jobj) error {
	b.WriteByte('{')
	for i, key := range o.keys {
		if i > 0 {
			b.WriteByte(',')
		}
		writeString(b, key)
		b.WriteByte(':')
		if err := writeJSON(b, o.vals[key]); err != nil {
			return err
		}
	}
	b.WriteByte('}')
	return nil
}

func asString(v any) string {
	if s, ok := v.(string); ok {
		return s
	}
	return ""
}

func asMap(v any) map[string]any {
	if m, ok := v.(map[string]any); ok {
		return m
	}
	return nil
}

func asBool(v any) bool {
	if b, ok := v.(bool); ok {
		return b
	}
	return false
}

func asList(v any) []any {
	if l, ok := v.([]any); ok {
		return l
	}
	return nil
}

func asJobj(v any) *jobj {
	if o, ok := v.(*jobj); ok {
		return o
	}
	return newJobj()
}

func asObj(v any) *obj {
	if o, ok := v.(*obj); ok {
		return o
	}
	return &obj{vals: map[string]any{}}
}
