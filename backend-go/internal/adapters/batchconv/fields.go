package batchconv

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
