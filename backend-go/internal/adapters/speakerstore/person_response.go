package speakerstore

import (
	"math"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// projectPerson mirrors the public Person model. Learning evidence is used to derive
// readiness and confidence, and the underlying evidence never enters the response.
func projectPerson(row fields, id string) (fields, error) {
	out := fields{"id": id, "speech_samples_version": int64(3), "pinned": false, "confidence_reasons": []any{}}
	if truthy(row["id"]) {
		out["id"] = row["id"]
	}
	out["name"] = row["name"]
	copyFields(out, row, "speech_samples_version", "pinned", "voice_speech_seconds", "voice_needed_seconds",
		"conversation_count", "talk_seconds", "auto_conversation_count")
	if !personTimes(out, row) || !personSamples(out, row) ||
		!personLearning(out, row) || !personConfidence(out, row) || !personScalars(out) {
		return nil, speakers.ErrPersonMissing
	}
	return out, nil
}

func copyFields(out, row fields, keys ...string) {
	for _, key := range keys {
		if value, exists := row[key]; exists {
			out[key] = value
		} else if _, hasDefault := out[key]; !hasDefault {
			out[key] = nil
		}
	}
}

func personScalars(out fields) bool {
	if _, ok := out["name"].(string); !ok {
		return false
	}
	if _, ok := out["id"].(string); !ok {
		return false
	}
	pinned, ok := personBool(out["pinned"])
	if !ok {
		return false
	}
	out["pinned"] = pinned
	for _, key := range []string{"speech_samples_version", "conversation_count", "auto_conversation_count", "labels_to_confirm"} {
		if key != "speech_samples_version" && out[key] == nil {
			continue
		}
		n, valid := personInt(out[key])
		if !valid {
			return false
		}
		out[key] = n
	}
	return true
}

func personBool(value any) (bool, bool) {
	switch v := value.(type) {
	case bool:
		return v, true
	case int:
		return v == 1, v == 0 || v == 1
	case int64:
		return v == 1, v == 0 || v == 1
	case float64:
		return v == 1, v == 0 || v == 1
	case []byte:
		return personBool(string(v))
	case string:
		switch strings.ToLower(v) {
		case "1", "on", "t", "true", "y", "yes":
			return true, true
		case "0", "off", "f", "false", "n", "no":
			return false, true
		}
	}
	return false, false
}

func personInt(value any) (int64, bool) {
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
		return personInt(string(v))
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

func personTimes(out, row fields) bool {
	for _, key := range []string{"created_at", "updated_at", "pinned_at", "last_labeled_at", "last_heard_at"} {
		out[key] = nil
		if value := row[key]; value != nil {
			stamp := wireTime(timestamp(value))
			if stamp == "" {
				return false
			}
			out[key] = stamp
		}
	}
	return true
}

func personSamples(out, row fields) bool {
	out["speech_samples"], out["speech_sample_transcripts"] = []string{}, nil
	for _, key := range []string{"speech_samples", "speech_sample_transcripts"} {
		value, exists := row[key]
		if !exists || (key == "speech_sample_transcripts" && value == nil) {
			continue
		}
		list, ok := value.([]any)
		if !ok {
			return false
		}
		strs := make([]string, len(list))
		for i, entry := range list {
			text, ok := entry.(string)
			if !ok {
				return false
			}
			strs[i] = text
		}
		out[key] = strs
	}
	return true
}

func personLearning(out, row fields) bool {
	readiness := field[string](row, "voice_readiness")
	_, hasEmbedding := row["speaker_embedding"]
	if hasEmbedding || !slices.Contains([]string{"ready", "unknown", "not_learned", "saved_sample_awaiting_embedding"}, readiness) {
		readiness = voiceReadiness(row)
	}
	out["voice_readiness"] = readiness
	learning := row["voice_learning_state"]
	switch {
	case readiness == "ready" && learning != "disabled":
		learning = "learned"
	case learning == nil || learning == "learned":
		learning = "unknown"
	}
	out["voice_learning_state"] = learning
	return slices.Contains([]any{"learned", "pending", "needs_more_speech", "disabled", "unknown"}, learning)
}

func voiceReadiness(row fields) string {
	samples, ok := row["speech_samples"].([]any)
	if !ok {
		return "unknown"
	}
	if len(samples) == 0 {
		return "not_learned"
	}
	if field[int64](row, "speech_samples_version") < 3 {
		return "unknown"
	}
	if row["speaker_embedding"] == nil {
		return "saved_sample_awaiting_embedding"
	}
	vector, ok := row["speaker_embedding"].([]any)
	if !ok {
		return "unknown"
	}
	if len(vector) == 0 {
		return "saved_sample_awaiting_embedding"
	}
	var nonzero bool
	for _, component := range vector {
		switch component.(type) {
		case int64, float64:
			n := number(component)
			if math.IsNaN(n) || math.IsInf(n, 0) {
				return "unknown"
			}
			nonzero = nonzero || n != 0
		default:
			return "unknown"
		}
	}
	if nonzero {
		return "ready"
	}
	return "unknown"
}

func personConfidence(out, row fields) bool {
	claimed, hasClaim := row["confidence"]
	evidence, hasEvidence := row["label_evidence"]
	if hasClaim && !hasEvidence {
		copyFields(out, row, "confidence_reasons", "labels_to_confirm")
		return slices.Contains([]any{"unknown", "confirmed", "likely", "unverified"}, claimed) &&
			copyConfidence(out, claimed, out["confidence_reasons"])
	}
	out["confidence"], out["labels_to_confirm"], out["last_labeled_at"] = "unknown", nil, nil
	raw, ok := evidence.(fields)
	if !ok {
		return true
	}
	if marked := wireTime(field[time.Time](raw, "last_labeled_at")); marked != "" {
		out["last_labeled_at"] = marked
	}
	band, reasons, labels := derivedConfidence(raw, out["voice_readiness"] == "ready")
	out["confidence"], out["confidence_reasons"], out["labels_to_confirm"] = band, reasons, labels
	return true
}

func copyConfidence(out fields, claimed, reasons any) bool {
	entries, ok := reasons.([]any)
	if !ok {
		return false
	}
	visible := make([]fields, 0, len(entries))
	for _, value := range entries {
		reason, ok := value.(fields)
		if !ok {
			return false
		}
		code, ok := reason["code"].(string)
		if !ok {
			return false
		}
		count := int64(1)
		if value, exists := reason["count"]; exists {
			count, ok = personInt(value)
			if !ok {
				return false
			}
		}
		visible = append(visible, fields{"code": code, "count": count})
	}
	out["confidence"], out["confidence_reasons"] = claimed, visible
	return true
}

func derivedConfidence(evidence fields, ready bool) (string, []any, any) {
	weights := []struct {
		key    string
		weight int64
	}{{"manual_labels", 3}, {"card_confirms", 2}, {"card_picks", 2}, {"auto_confirmed", 1}, {"auto_corrected", -2}}
	reasons := []any{}
	var points int64
	var backed bool
	for _, counter := range weights {
		raw, exists := evidence[counter.key]
		count, ok := raw.(int64)
		if exists && (!ok || count < 0) {
			return "unknown", []any{}, nil
		}
		if count > 0 {
			reasons = append(reasons, fields{"code": counter.key, "count": count})
			points += counter.weight * count
			backed = backed || counter.weight > 0
		}
	}
	voice := "needs_voice"
	if ready {
		voice = "voice_ready"
		points++
	}
	reasons = append(reasons, fields{"code": voice, "count": 1})
	if !backed {
		reasons = append(reasons, fields{"code": "never_confirmed", "count": 1})
	}
	if backed && ready && points >= 6 {
		return "confirmed", reasons, nil
	}
	band := "unverified"
	if backed && points >= 2 {
		band = "likely"
	}
	missing := int64(6) - points
	if !ready {
		missing--
	}
	labels := (max(missing, 0) + 2) / 3
	if !backed {
		labels = max(labels, 1)
	}
	if labels == 0 {
		return band, reasons, nil
	}
	return band, reasons, labels
}

// ReadPerson uses the same Person schema as pin and applies the learning
// defaults used when the person has no active enrollment.
func ReadPerson(row map[string]any, id string) (map[string]any, error) {
	if stored, ok := row["id"]; ok {
		var valid bool
		id, valid = stored.(string)
		if !valid {
			return nil, speakers.ErrPersonMissing
		}
	}
	view, err := projectPerson(row, id)
	if err != nil {
		return nil, err
	}
	if !truthy(row["voice_learning_job"]) && view["voice_learning_state"] == "pending" {
		view["voice_learning_state"] = "unknown"
	}
	if view["voice_learning_state"] != "needs_more_speech" {
		view["voice_needed_seconds"] = nil
	}
	for _, k := range []string{"voice_speech_seconds", "voice_needed_seconds", "talk_seconds"} {
		switch v := view[k].(type) {
		case nil:
		case float64:
			view[k] = apix.Float(v)
		case int64:
			view[k] = apix.Float(v)
		default:
			return nil, speakers.ErrPersonMissing
		}
	}
	return view, nil
}
