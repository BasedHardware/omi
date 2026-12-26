package pyvalue

import (
	"math"
	"strconv"
	"strings"
)

// Int64 accepts whole numeric values, booleans and base-ten integer text.
// Callers handle legacy decimal strings and native ints where supported.
func Int64(value any) (int64, bool) {
	switch v := value.(type) {
	case int64:
		return v, true
	case string:
		n, err := strconv.ParseInt(strings.TrimSpace(v), 10, 64)
		return n, err == nil
	case float64:
		if v >= -0x1p63 && v < 0x1p63 && math.Trunc(v) == v {
			return int64(v), true
		}
	case bool:
		if v {
			return 1, true
		}
		return 0, true
	}
	return 0, false
}
