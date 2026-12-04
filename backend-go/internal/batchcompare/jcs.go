package batchcompare

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"math/big"
	"slices"
	"strings"
	"unicode/utf16"
	"unicode/utf8"
)

// ErrInvalidJSON is returned for input outside the canonical JSON domain.
var ErrInvalidJSON = errors.New("invalid canonical JSON input")

// Encode returns one canonical record, with no trailing newline.
func Encode(record Record) ([]byte, error) {
	raw, err := recordJSON(prepareRecord(record))
	if err != nil {
		return nil, err
	}
	node, err := parseJSON(raw)
	if err != nil {
		return nil, err
	}
	return appendCanonical(nil, node)
}

func prepareRecord(record Record) Record {
	if record.Schema == "" {
		record.Schema = Schema
	}
	record.Shared = emptyMap(record.Shared)
	record.Issued = emptyMap(record.Issued)
	record.Duration = emptyMap(record.Duration)
	record.Instant = emptyMap(record.Instant)
	record.Digest = emptyMap(record.Digest)
	record.Evidence = emptyMap(record.Evidence)
	if record.External == nil {
		record.External = []External{}
	}
	return record
}

func emptyMap[V any](bag map[string]V) map[string]V {
	if bag == nil {
		return map[string]V{}
	}
	return bag
}

// CanonicalJSON encodes a JSON value using RFC 8785.
func CanonicalJSON(value any) ([]byte, error) {
	raw, err := json.Marshal(value)
	if err != nil {
		return nil, ErrInvalidJSON
	}
	node, err := parseJSON(raw)
	if err != nil {
		return nil, err
	}
	return appendCanonical(nil, node)
}

func parseJSON(raw []byte) (any, error) {
	if !utf8.Valid(raw) || !validSurrogates(raw) {
		return nil, ErrInvalidJSON
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	value, err := readValue(decoder, 0)
	if err != nil {
		return nil, ErrInvalidJSON
	}
	if _, err := decoder.Token(); !errors.Is(err, io.EOF) {
		return nil, ErrInvalidJSON
	}
	return value, nil
}

func readValue(decoder *json.Decoder, depth int) (any, error) {
	if depth > 64 {
		return nil, ErrInvalidJSON
	}
	token, err := decoder.Token()
	if err != nil {
		return nil, ErrInvalidJSON
	}
	switch token {
	case json.Delim('{'):
		return readObject(decoder, depth+1)
	case json.Delim('['):
		return readArray(decoder, depth+1)
	default:
		return token, nil
	}
}

func readObject(decoder *json.Decoder, depth int) (map[string]any, error) {
	object := make(map[string]any)
	for decoder.More() {
		token, err := decoder.Token()
		key, ok := token.(string)
		if err != nil || !ok {
			return nil, ErrInvalidJSON
		}
		if _, duplicate := object[key]; duplicate {
			return nil, ErrInvalidJSON
		}
		value, err := readValue(decoder, depth)
		if err != nil {
			return nil, err
		}
		object[key] = value
	}
	return object, closeValue(decoder, '}')
}

func readArray(decoder *json.Decoder, depth int) ([]any, error) {
	array := []any{}
	for decoder.More() {
		value, err := readValue(decoder, depth)
		if err != nil {
			return nil, err
		}
		array = append(array, value)
	}
	return array, closeValue(decoder, ']')
}

func closeValue(decoder *json.Decoder, want json.Delim) error {
	if token, err := decoder.Token(); err != nil || token != want {
		return ErrInvalidJSON
	}
	return nil
}

func appendCanonical(out []byte, value any) ([]byte, error) {
	switch node := value.(type) {
	case map[string]any:
		return appendObject(out, node)
	case []any:
		return appendArray(out, node)
	case string:
		return appendString(out, node), nil
	case json.Number:
		number, err := node.Float64()
		if err != nil || !exactWireInteger(node, number) {
			return nil, ErrInvalidJSON
		}
		// RFC 8785 follows ECMAScript, including negative zero.
		if number == 0 {
			return append(out, '0'), nil
		}
		raw, err := json.Marshal(number)
		if err != nil {
			return nil, ErrInvalidJSON
		}
		return append(out, raw...), nil
	case nil:
		return append(out, "null"...), nil
	case bool:
		if node {
			return append(out, "true"...), nil
		}
		return append(out, "false"...), nil
	default:
		return nil, ErrInvalidJSON
	}
}

// Plain JSON integers are often identities. Reject rounding on encode so
// a Go writer cannot silently change an identity Python would have refused.
func exactWireInteger(node json.Number, number float64) bool {
	text := node.String()
	if strings.ContainsAny(text, ".eE") {
		return true
	}
	integer, ok := new(big.Int).SetString(text, 10)
	binary, _ := new(big.Float).SetFloat64(number).Int(nil)
	return ok && integer.Cmp(binary) == 0
}

func appendObject(out []byte, object map[string]any) ([]byte, error) {
	keys := make([]string, 0, len(object))
	for key := range object {
		keys = append(keys, key)
	}
	slices.SortFunc(keys, func(a, b string) int {
		return slices.Compare(utf16.Encode([]rune(a)), utf16.Encode([]rune(b)))
	})
	out = append(out, '{')
	for i, key := range keys {
		if i > 0 {
			out = append(out, ',')
		}
		out = append(appendString(out, key), ':')
		var err error
		out, err = appendCanonical(out, object[key])
		if err != nil {
			return nil, err
		}
	}
	return append(out, '}'), nil
}

func appendArray(out []byte, array []any) ([]byte, error) {
	out = append(out, '[')
	for i, node := range array {
		if i > 0 {
			out = append(out, ',')
		}
		var err error
		out, err = appendCanonical(out, node)
		if err != nil {
			return nil, err
		}
	}
	return append(out, ']'), nil
}

func appendString(out []byte, value string) []byte {
	const hex = "0123456789abcdef"
	const controls = "\b\t\n\f\r"
	const escapes = "btnfr"
	out = append(out, '"')
	for _, b := range []byte(value) {
		switch {
		case b == '"' || b == '\\':
			out = append(out, '\\', b)
		case b >= 0x20:
			out = append(out, b)
		case strings.IndexByte(controls, b) >= 0:
			out = append(out, '\\', escapes[strings.IndexByte(controls, b)])
		default:
			out = append(out, '\\', 'u', '0', '0', hex[b>>4], hex[b&15])
		}
	}
	return append(out, '"')
}
