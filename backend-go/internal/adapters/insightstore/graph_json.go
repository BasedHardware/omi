package insightstore

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"maps"
	"math"
	"slices"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

func contractID(namespace string, value map[string]any) string {
	raw, err := canonicalJSON(value)
	if err != nil {
		return ""
	}
	sum := sha256.Sum256(append([]byte(namespace+"|"), raw...))
	return hex.EncodeToString(sum[:])
}

func canonicalJSON(value any) ([]byte, error) {
	var b bytes.Buffer
	if !appendValue(&b, value, 0) {
		return nil, errors.New("invalid canonical JSON value")
	}
	return b.Bytes(), nil
}

func appendValue(b *bytes.Buffer, value any, depth int) bool {
	switch v := value.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		b.WriteString(strconv.FormatBool(v))
	case int64:
		b.WriteString(strconv.FormatInt(v, 10))
	case float64:
		if math.IsNaN(v) || math.IsInf(v, 0) {
			return false
		}
		b.WriteString(pyvalue.Float(v))
	case string:
		pyvalue.WriteString(b, v)
	case map[string]any:
		return appendObject(b, v, depth)
	case []any:
		return appendList(b, v, depth)
	default:
		return false
	}
	return true
}

func appendObject(b *bytes.Buffer, obj map[string]any, depth int) bool {
	if depth > 10 {
		return false
	}
	b.WriteByte('{')
	for i, key := range slices.Sorted(maps.Keys(obj)) {
		if i != 0 {
			b.WriteByte(',')
		}
		pyvalue.WriteString(b, key)
		b.WriteByte(':')
		if !appendValue(b, obj[key], depth+1) {
			return false
		}
	}
	b.WriteByte('}')
	return true
}

func appendList(b *bytes.Buffer, list []any, depth int) bool {
	if depth > 10 {
		return false
	}
	b.WriteByte('[')
	for i, item := range list {
		if i != 0 {
			b.WriteByte(',')
		}
		if !appendValue(b, item, depth+1) {
			return false
		}
	}
	b.WriteByte(']')
	return true
}
