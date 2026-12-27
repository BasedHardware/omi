package speakerstore

import (
	"math"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
)

func removeContribution(row fields, path string, update fields) error {
	base := fieldMap(row["person_voice_base"])
	if base == nil {
		if truthy(row["person_voice_base"]) {
			return speakers.ErrInvalidState
		}
		base = fields{}
	}
	samples := field[[]any](base, "samples")
	texts := field[[]any](base, "transcripts")
	if slices.Contains(samples, any(path)) {
		var paths, transcripts = []any{}, []any{}
		for i, sample := range samples {
			if sample == path {
				continue
			}
			paths = append(paths, sample)
			if i < len(texts) {
				transcripts = append(transcripts, texts[i])
			}
		}
		base["embedding"], base["samples"], base["transcripts"] = nil, paths, transcripts
	}
	entries, err := sampleList(row, "person_voice_confirmations")
	if err != nil {
		return err
	}
	kept := []any{}
	for _, item := range entries {
		entry := fieldMap(item)
		if entry["sample_path"] != path {
			kept = append(kept, entry)
		}
	}
	return rebuildProfile(base, kept, update)
}

func rebuildProfile(base fields, remaining []any, update fields) error {
	paths := append([]any{}, field[[]any](base, "samples")...)
	transcripts := append([]any{}, field[[]any](base, "transcripts")...)
	source := base["source"]
	vectors := []any{base["embedding"]}
	for _, item := range remaining {
		entry := fieldMap(item)
		for _, k := range []string{"sample_path", "transcript", "source", "embedding"} {
			if _, ok := entry[k]; !ok {
				return speakers.ErrInvalidState
			}
		}
		paths = append(paths, entry["sample_path"])
		transcripts = append(transcripts, entry["transcript"])
		vectors = append(vectors, entry["embedding"])
		source = entry["source"]
	}
	centroid, err := meanVoice(vectors)
	if err != nil {
		return err
	}
	update["person_voice_base"], update["person_voice_confirmations"] = base, remaining
	update["speech_samples"], update["speech_sample_transcripts"] = paths, transcripts
	update["speech_sample_source"], update["speech_samples_version"] = source, 3
	update["speaker_embedding"] = nil
	if centroid != nil {
		update["speaker_embedding"] = centroid
	}
	return nil
}

// Normalize individual contributions in double precision, then take
// the normalized mean in float32 like speaker_match.mean_embedding.
func meanVoice(vectors []any) ([]float64, error) {
	var sum []float32
	count := 0
	for _, raw := range vectors {
		vector, ok := raw.([]any)
		if !ok {
			continue
		}
		norm := voiceSquared(vector)
		if norm == 0 || math.IsNaN(norm) || math.IsInf(norm, 0) {
			continue
		}
		if count == 0 {
			sum = make([]float32, len(vector))
		}
		if len(sum) != len(vector) {
			return nil, speakers.ErrInvalidState
		}
		norm = math.Sqrt(norm)
		for i, v := range vector {
			sum[i] += float32(number(v) / norm)
		}
		count++
	}
	if count == 0 {
		return nil, nil
	}
	var squared float64
	for i := range sum {
		sum[i] /= float32(count)
		squared += float64(sum[i]) * float64(sum[i])
	}
	norm := float32(math.Sqrt(float64(float32(squared))))
	result := make([]float64, len(sum))
	for i, v := range sum {
		if norm > 0 {
			v /= norm
		}
		result[i] = float64(v)
	}
	return result, nil
}

func voiceSquared(vector []any) float64 {
	var norm float64
	for _, v := range vector {
		switch v.(type) {
		case int64, float64:
			norm += number(v) * number(v)
		default:
			return math.NaN()
		}
	}
	return norm
}
