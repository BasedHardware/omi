package pyvalue

import (
	"math"
	"strconv"
	"strings"
)

// Integer coerces stored values for Pydantic integer fields.
func Integer(value any) (int64, bool) {
	switch v := value.(type) {
	case int64:
		return v, true
	case int:
		return int64(v), true
	case bool:
		if v {
			return 1, true
		}
		return 0, true
	case float64:
		if v != math.Trunc(v) || v < math.MinInt64 || v >= 1<<63 {
			return 0, false
		}
		return int64(v), true
	case []byte:
		return Integer(string(v))
	case string:
		whole, fraction, dot := strings.Cut(strings.TrimSpace(v), ".")
		if dot && (fraction == "" || strings.Trim(fraction, "0") != "") {
			return 0, false
		}
		// Separators are legal only between decimal digits.
		digits := strings.TrimLeft(whole, "+-")
		for part := range strings.SplitSeq(digits, "_") {
			if part == "" || strings.Trim(part, "0123456789") != "" {
				return 0, false
			}
		}
		n, err := strconv.ParseInt(strings.ReplaceAll(whole, "_", ""), 10, 64)
		return n, err == nil
	}
	return 0, false
}
