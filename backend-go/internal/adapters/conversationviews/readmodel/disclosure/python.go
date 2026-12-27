package disclosure

import (
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// field is dict.get(name, missing): a stored null is not missing.
func field(fields map[string]any, name string, missing any) any {
	if v, ok := fields[name]; ok {
		return v
	}
	return missing
}

// as is v when Python's isinstance(v, T) holds, else T's zero value.
func as[T any](v any) T {
	x, ok := v.(T)
	if !ok {
		var zero T
		return zero
	}
	return x
}

// validID is media_disclosure._valid_id.
func validID(v any) (string, bool) {
	id, ok := v.(string)
	return id, ok && id != "" && !strings.Contains(id, "/")
}

// truthy is Python's bool() over the values docstore decodes.
func truthy(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case string:
		return x != ""
	case []any:
		return len(x) > 0
	case map[string]any:
		return len(x) > 0
	case []byte:
		return len(x) > 0
	default:
		n, isNumber := pyvalue.Number(v)
		return !isNumber || n != 0
	}
}
