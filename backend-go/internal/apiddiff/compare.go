// Package apiddiff compares paired observations without performing network I/O.
package apiddiff

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"maps"
	"math/big"
	"slices"
	"strings"
	"unicode/utf8"
)

// Response contains only the metadata safe to retain and a transient body.
type Response struct {
	Status       int    `json:"status"`
	Media        string `json:"media_type"`
	CacheControl string `json:"-"`
	Error        string `json:"error,omitempty"`
	Body         []byte `json:"-"`
	Micros       int64  `json:"-"`
}

const maxDifferences = 100

// Compare reports differences at JSON pointers without recording payload values.
func Compare(a, b Response) []string {
	var diffs []string
	if a.Error != "" || b.Error != "" {
		return []string{"request_error"}
	}
	if a.Status != b.Status {
		diffs = append(diffs, "status")
	}
	if a.Media != b.Media {
		diffs = append(diffs, "media_type")
	}
	if a.CacheControl != b.CacheControl {
		diffs = append(diffs, "cache_control")
	}
	if len(a.Body) == 0 && len(b.Body) == 0 {
		return diffs
	}
	if !isJSON(a.Media) || !isJSON(b.Media) {
		if !bytes.Equal(a.Body, b.Body) {
			diffs = append(diffs, "body")
		}
		return diffs
	}
	x, okX := decode(a.Body)
	y, okY := decode(b.Body)
	if okX && okY {
		walk(&diffs, "", x, y)
	} else {
		diffs = append(diffs, "invalid_json")
	}
	return diffs
}

func isJSON(media string) bool {
	return media == "application/json" || strings.HasSuffix(media, "+json")
}

func decode(data []byte) (any, bool) {
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	var v any
	if !utf8.Valid(data) || d.Decode(&v) != nil {
		return nil, false
	}
	return v, d.Decode(new(any)) == io.EOF
}

type missing struct{}

func kind(v any) string {
	switch n := v.(type) {
	case missing:
		return "missing"
	case nil:
		return "null"
	case []any:
		if len(n) == 0 {
			return "[]"
		}
		return "array"
	case map[string]any:
		if len(n) == 0 {
			return "{}"
		}
		return "object"
	case json.Number:
		if strings.ContainsAny(string(n), ".eE") {
			return "float"
		}
		return "int"
	case bool:
		return "bool"
	default:
		return "string"
	}
}

func field(m map[string]any, k string) any {
	if v, ok := m[k]; ok {
		return v
	}
	return missing{}
}

func walk(out *[]string, path string, a, b any) {
	if len(*out) >= maxDifferences {
		return
	}
	switch x := a.(type) {
	case map[string]any:
		if y, ok := b.(map[string]any); ok {
			objects(out, path, x, y)
			return
		}
	case []any:
		if y, ok := b.([]any); ok {
			if len(x) != len(y) {
				*out = append(*out, path+": array length")
			}
			for i := range min(len(x), len(y)) {
				walk(out, fmt.Sprintf("%s/%d", path, i), x[i], y[i])
			}
			return
		}
	default:
		if a == b {
			return
		}
	}
	left, right := kind(a), kind(b)
	if left != right {
		*out = append(*out, path+": "+left+" vs "+right)
		return
	}
	if x, ok := a.(json.Number); ok {
		if y, isNumber := b.(json.Number); isNumber && equalNumbers(x, y) {
			return
		}
	}
	*out = append(*out, path+": "+left+" value")
}

func equalNumbers(a, b json.Number) bool {
	x, ok := new(big.Rat).SetString(string(a))
	y, valid := new(big.Rat).SetString(string(b))
	return ok && valid && x.Cmp(y) == 0
}

func objects(out *[]string, path string, x, y map[string]any) {
	keys := slices.Collect(maps.Keys(x))
	for k := range y {
		if _, exists := x[k]; !exists {
			keys = append(keys, k)
		}
	}
	slices.Sort(keys)
	for _, k := range keys {
		part := strings.ReplaceAll(strings.ReplaceAll(k, "~", "~0"), "/", "~1")
		walk(out, path+"/"+part, field(x, k), field(y, k))
	}
}
