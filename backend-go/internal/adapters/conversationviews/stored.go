package conversationviews

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// storedWire copies the capture fields the listen path writes, as Python's Conversation
// model serializes them. A value of another type is refused rather than reshaped.
func storedWire(fields map[string]any) (map[string]any, error) {
	wire := make(map[string]any)
	for _, key := range []string{"client_device_id", "client_platform", "call_id"} {
		switch value := fields[key].(type) {
		case nil:
		case string:
			wire[key] = value
		default:
			return nil, ErrUnsupported
		}
	}
	for _, key := range []string{"uses_custom_stt", "private_cloud_sync_enabled"} {
		switch value := fields[key].(type) {
		case nil:
		case bool:
			wire[key] = value
		default:
			return nil, ErrUnsupported
		}
	}
	if raw, present := fields["external_data"]; present && raw != nil {
		object, ok := raw.(map[string]any)
		value, valid := pythonJSON(object)
		if !ok || !valid {
			return nil, ErrUnsupported
		}
		wire["external_data"] = value
	}
	return wire, nil
}

// pythonJSON renders a Firestore value as Pydantic serializes an untyped dict entry.
func pythonJSON(raw any) (any, bool) {
	switch value := raw.(type) {
	case nil, string, bool, int64:
		return value, true
	case float64:
		return apix.Float(value), true
	case time.Time:
		value = value.UTC()
		if value.Nanosecond()/1000 == 0 {
			return value.Format("2006-01-02T15:04:05Z"), true
		}
		return value.Format("2006-01-02T15:04:05.000000Z"), true
	case map[string]any:
		out := make(map[string]any, len(value))
		for key, item := range value {
			converted, ok := pythonJSON(item)
			if !ok {
				return nil, false
			}
			out[key] = converted
		}
		return out, true
	case []any:
		out := make([]any, len(value))
		for i, item := range value {
			converted, ok := pythonJSON(item)
			if !ok {
				return nil, false
			}
			out[i] = converted
		}
		return out, true
	}
	return nil, false
}
