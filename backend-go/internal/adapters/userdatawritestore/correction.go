// Review corrections must fit the memory projection and name a fact linked by the stored review.

package userdatawritestore

import (
	"bytes"
	"encoding/json"
	"slices"
	"strings"
)

func validCorrection(row, correction doc) bool {
	if !validValue(correction, 0) || !fitsJSON(correction, 32*1024) {
		return false
	}
	if raw, exists := correction["arg_changes"]; exists {
		if args, ok := raw.(doc); !ok || !fitsJSON(args, 8*1024) {
			return false
		}
	}
	target := str(row["fact_id"])
	if raw, exists := correction["target_fact_id"]; exists {
		target = str(raw)
	}
	if strings.TrimSpace(target) == "" || strings.Contains(target, "/") {
		return false
	}
	conflicts, ok := row["conflict_with"].([]any)
	return target == row["fact_id"] || (ok && row["authority"] != "canonical_memory" && slices.Contains(conflicts, any(target)))
}

func validValue(v any, depth int) bool {
	switch x := v.(type) {
	case string:
		return len(x) <= 2048
	case doc:
		if depth >= 4 || len(x) > 16 {
			return false
		}
		for key, child := range x {
			if len(key) > 2048 || !validValue(child, depth+1) {
				return false
			}
		}
	case []any:
		if depth >= 4 || len(x) > 32768 {
			return false
		}
		for _, child := range x {
			if !validValue(child, depth+1) {
				return false
			}
		}
	}
	return true
}

// Count non-ASCII characters as JSON escapes like the Python memory reader.
func fitsJSON(v doc, limit int) bool {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if enc.Encode(v) != nil || buf.Len()-1 > limit {
		return false
	}
	for _, r := range strings.TrimSuffix(buf.String(), "\n") {
		switch {
		case r > 0xffff:
			limit -= 12
		case r >= 0x7f:
			limit -= 6
		default:
			limit--
		}
	}
	return limit >= 0
}
