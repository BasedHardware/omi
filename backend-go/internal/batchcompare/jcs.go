package batchcompare

import (
	"bytes"
	"encoding/json"
	"encoding/json/jsontext"
	jsonv2 "encoding/json/v2"
	"errors"
	"math/big"
	"strings"
)

// ErrInvalidJSON is returned for input outside the canonical JSON domain.
var ErrInvalidJSON = errors.New("invalid canonical JSON input")

// Encode returns one canonical record, with no trailing newline.
func Encode(record Record) ([]byte, error) {
	raw, err := marshalWire(prepareRecord(record))
	if err != nil {
		return nil, ErrInvalidRecord
	}
	if _, err := Decode(raw); err != nil {
		return nil, err
	}
	return canonicalize(raw)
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

// Preserve the record's standard encoding/json representation, while requiring
// well-formed Unicode and unique object keys even inside raw JSON values.
func marshalWire(value any) ([]byte, error) {
	return jsonv2.Marshal(value, json.DefaultOptionsV1(), jsontext.AllowInvalidUTF8(false), jsontext.AllowDuplicateNames(false))
}

// CanonicalJSON encodes a JSON value using RFC 8785.
func CanonicalJSON(value any) ([]byte, error) {
	raw, err := marshalWire(value)
	if err != nil {
		return nil, ErrInvalidJSON
	}
	return canonicalize(raw)
}

func canonicalize(raw []byte) ([]byte, error) {
	node, err := parseJSON(raw)
	if err != nil || !wireNumbersFit(node) {
		return nil, ErrInvalidJSON
	}
	canonical := jsontext.Value(raw)
	if err := canonical.Canonicalize(); err != nil {
		return nil, ErrInvalidJSON
	}
	return canonical, nil
}

func parseJSON(raw []byte) (any, error) {
	if !jsontext.Value(raw).IsValid() {
		return nil, ErrInvalidJSON
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	var value any
	if err := decoder.Decode(&value); err != nil {
		return nil, ErrInvalidJSON
	}
	return value, nil
}

func wireNumbersFit(node any) bool {
	switch value := node.(type) {
	case json.Number:
		return exactWireInteger(value)
	case map[string]any:
		for _, value := range value {
			if !wireNumbersFit(value) {
				return false
			}
		}
	case []any:
		for _, value := range value {
			if !wireNumbersFit(value) {
				return false
			}
		}
	}
	return true
}

// Plain JSON integers are often identities. Reject rounding on encode so
// a Go writer cannot silently change an identity Python would have refused.
func exactWireInteger(node json.Number) bool {
	number, err := node.Float64()
	if err != nil {
		return false
	}
	text := node.String()
	if strings.ContainsAny(text, ".eE") {
		return true
	}
	integer, ok := new(big.Int).SetString(text, 10)
	binary, _ := new(big.Float).SetFloat64(number).Int(nil)
	return ok && integer.Cmp(binary) == 0
}
