package batchconv

import (
	"math"
	"time"
)

func effectiveField(fields, current map[string]any, key string) any {
	if raw, ok := fields[key]; ok {
		return raw
	}
	return current[key]
}

func copyFields(fields map[string]any, keys ...string) map[string]any {
	result := make(map[string]any, len(keys))
	for _, name := range keys {
		if raw, ok := fields[name]; ok {
			result[name] = raw
		}
	}
	return result
}

// Keep the ambient cohort aligned with config.batch_pipeline_ambient.deliberate.
func deliberateFinish(stored map[string]any) bool {
	for _, key := range []string{
		"manual_end", "native_manual_end", "v3_manual_end", "v3_manual_end_requested",
		"v3_end_requested_at", "v3_manual_cut_at", "v3_native_manual_stop",
		"v3_native_manual_input_revision", "v3_finish_requested", "deliberate_finish", "direct_finish",
	} {
		if truthy(stored[key]) {
			return true
		}
	}
	return false
}

func partTime(seconds float64) time.Time {
	whole, fraction := math.Modf(seconds)
	return time.Unix(int64(whole), int64(math.Round(fraction*1e6))*1e3).UTC()
}

func truthy(raw any) bool {
	switch v := raw.(type) {
	case nil:
		return false
	case bool:
		return v
	case string:
		return v != ""
	case int64:
		return v != 0
	case float64:
		return v != 0
	case map[string]any:
		return len(v) != 0
	case []any:
		return len(v) != 0
	default:
		return true
	}
}
