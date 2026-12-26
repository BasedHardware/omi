package stagedtasks

import (
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// MarshalJSON preserves Python's six fractional digits for Firestore timestamps.
func (d Document) MarshalJSON() ([]byte, error) {
	return json.Marshal(wireObject(d))
}

func wireObject(fields map[string]any) map[string]any {
	if fields == nil {
		return nil
	}
	out := make(map[string]any, len(fields))
	for key, value := range fields {
		out[key] = wireValue(value)
	}
	return out
}

func wireValue(value any) any {
	switch value := value.(type) {
	case float64:
		return apix.Float(value)
	case time.Time:
		if value.Nanosecond()/1000 == 0 {
			return value.Format(time.RFC3339)
		}
		return value.Format("2006-01-02T15:04:05.000000Z07:00")
	case map[string]any:
		return wireObject(value)
	case []any:
		if value == nil {
			return nil
		}
		out := make([]any, len(value))
		for i, item := range value {
			out[i] = wireValue(item)
		}
		return out
	default:
		return value
	}
}
