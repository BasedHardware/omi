package transcribehttpstore

import (
	"math"
	"slices"
)

type record = map[string]any

const (
	poolKey    = "person_voice_confirmations"
	baseKey    = "person_voice_base"
	samplesKey = "speech_samples"
	sourceKey  = "speech_sample_source"
)

func array(value any) []any {
	v, ok := value.([]any)
	if !ok {
		return nil
	}
	return v
}

func fields(value any) record {
	v, ok := value.(record)
	if !ok {
		return nil
	}
	return v
}

// teachingIDs captures the teaching evidence seen just after deleting the
// named blob. A concurrent replacement can have a different set of segments.
func teachingIDs(data record, memory string) map[string]bool {
	ids := map[string]bool{}
	if data["is_dismissed"] == true || memory == "" {
		return ids
	}
	collect := func(source any) {
		src := fields(source)
		if src["conversation_id"] != memory {
			return
		}
		for _, id := range array(src["segment_ids"]) {
			if value, ok := id.(string); ok && value != "" {
				ids[value] = true
			}
		}
	}
	if data[poolKey] == nil {
		collect(data[sourceKey])
		return ids
	}
	collect(fields(data[baseKey])["source"])
	for _, entry := range array(data[poolKey]) {
		collect(fields(entry)["source"])
	}
	return ids
}

func taught(source any, memory string, ids map[string]bool) bool {
	src := fields(source)
	if src["conversation_id"] != memory {
		return false
	}
	for _, id := range array(src["segment_ids"]) {
		if value, ok := id.(string); ok && ids[value] {
			return true
		}
	}
	return false
}

func retract(data record, memory string, ids map[string]bool) (record, []string) {
	var update record
	if data[poolKey] == nil {
		if !taught(data[sourceKey], memory, ids) {
			return nil, nil
		}
		update = record{samplesKey: []any{}, "speech_sample_transcripts": []any{}, "speaker_embedding": nil, sourceKey: nil}
	} else {
		update = retractPool(data, memory, ids)
		if update == nil {
			return nil, nil
		}
	}
	var removed []string
	for _, value := range array(data[samplesKey]) {
		if path, ok := value.(string); ok && !slices.Contains(array(update[samplesKey]), value) {
			removed = append(removed, path)
		}
	}
	return update, removed
}

func retractPool(data record, memory string, ids map[string]bool) record {
	base := fields(data[baseKey])
	entries := array(data[poolKey])
	kept := make([]any, 0, len(entries))
	for _, entry := range entries {
		if !taught(fields(entry)["source"], memory, ids) {
			kept = append(kept, entry)
		}
	}
	if taught(base["source"], memory, ids) {
		base = record{}
	} else if len(kept) == len(entries) {
		return nil
	}
	if base == nil {
		base = record{}
	}
	samples := append([]any{}, array(base["samples"])...)
	transcripts := append([]any{}, array(base["transcripts"])...)
	source := base["source"]
	vectors := []any{base["embedding"]}
	for _, item := range kept {
		entry := fields(item)
		source = entry["source"]
		vectors = append(vectors, entry["embedding"])
		samples = append(samples, entry["sample_path"])
		transcripts = append(transcripts, entry["transcript"])
	}
	return record{baseKey: base, poolKey: kept, samplesKey: samples, "speech_sample_transcripts": transcripts,
		sourceKey: source, "speech_samples_version": 3, "speaker_embedding": centroid(vectors)}
}

func normalized(values []any) []float64 {
	v := make([]float64, len(values))
	var sum float64
	for i, value := range values {
		switch n := value.(type) {
		case float64:
			v[i] = n
		case int64:
			v[i] = float64(n)
		default:
			return nil
		}
		sum += v[i] * v[i]
	}
	if sum == 0 || math.IsInf(sum, 0) || math.IsNaN(sum) {
		return nil
	}
	norm := math.Sqrt(sum)
	for i := range v {
		v[i] /= norm
	}
	return v
}

// Each recording votes equally regardless of the original embedding norm.
func centroid(vectors []any) []float32 {
	var sum []float32
	var count float32
	for _, raw := range vectors {
		v := normalized(array(raw))
		if len(v) == 0 {
			continue
		}
		if sum == nil {
			sum = make([]float32, len(v))
		}
		if len(v) != len(sum) {
			return nil
		}
		for i, x := range v {
			sum[i] += float32(x)
		}
		count++
	}
	var squares float32
	for i := range sum {
		sum[i] /= count
		squares += sum[i] * sum[i]
	}
	if norm := float32(math.Sqrt(float64(squares))); norm > 0 {
		for i := range sum {
			sum[i] /= norm
		}
	}
	return sum
}
