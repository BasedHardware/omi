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
