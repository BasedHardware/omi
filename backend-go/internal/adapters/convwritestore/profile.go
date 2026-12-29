package convwritestore

import (
	"math"
	"strconv"
	"strings"
	"time"
)

// get_people_by_ids drops the whole Person when its stored fields cannot be
// parsed. A dismissed but well-formed profile still labels historical turns.
func addProfile(names map[string]string, id string, m row) {
	for k, v := range m {
		if !profileField(m, k, v) {
			return
		}
	}
	if stored, ok := m["id"].(string); ok {
		id = stored
	}
	if name := strings.TrimSpace(str(m["name"])); name != "" && !unnamed.MatchString(name) {
		names[id] = name
	}
}

func profileField(m row, k string, v any) bool {
	switch k {
	case "name", "id":
		_, ok := v.(string)
		return ok
	case "created_at", "updated_at", "last_heard_at", "pinned_at":
		return v == nil || profileDate(v)
	case "speech_samples_version":
		return profileNumber(v, true)
	case "conversation_count", "auto_conversation_count":
		return v == nil || profileNumber(v, true)
	case "voice_speech_seconds", "voice_needed_seconds", "talk_seconds":
		return v == nil || profileNumber(v, false)
	case "label_evidence":
		_, ok := v.(row)
		return ok || v == nil
	case "pinned":
		return validPin(v)
	case "speech_samples", "speech_sample_transcripts":
		return k == "speech_sample_transcripts" && v == nil || validSamples(v)
	case "voice_learning_state":
		switch v {
		case nil, "learned", "pending", "needs_more_speech", "disabled", "unknown":
			return true
		default:
			return m["voice_readiness"] == "ready"
		}
	case "last_labeled_at", "labels_to_confirm", "confidence", "confidence_reasons":
		return derivedConfidence(m) || validConfidence(k, v)
	}
	return true
}

func validPin(v any) bool {
	switch b := v.(type) {
	case bool:
		return true
	case string:
		switch strings.ToLower(b) {
		case "true", "false", "t", "f", "1", "0", "y", "n", "yes", "no", "on", "off":
			return true
		}
	}
	return numeric(v) && (number(v) == 0 || number(v) == 1)
}

func validSamples(v any) bool {
	entries, ok := v.([]any)
	if !ok {
		return false
	}
	for _, entry := range entries {
		if _, ok := entry.(string); !ok {
			return false
		}
	}
	return true
}

func validConfidence(k string, v any) bool {
	switch k {
	case "last_labeled_at":
		return v == nil || profileDate(v)
	case "labels_to_confirm":
		return v == nil || profileNumber(v, true)
	case "confidence":
		switch v {
		case "confirmed", "likely", "unknown", "unverified":
			return true
		}
		return false
	}
	reasons, ok := v.([]any)
	if !ok {
		return false
	}
	for _, item := range reasons {
		reason := obj(item)
		if _, ok := reason["code"].(string); !ok {
			return false
		}
		if n, ok := reason["count"]; ok && !profileNumber(n, true) {
			return false
		}
	}
	return true
}

func derivedConfidence(m row) bool {
	_, evidence := m["label_evidence"]
	_, confidence := m["confidence"]
	return evidence || !confidence
}

func profileNumber(v any, integer bool) bool {
	switch n := v.(type) {
	case bool, int64:
		return true
	case float64:
		return !integer || math.Trunc(n) == n
	case string:
		f, err := strconv.ParseFloat(strings.TrimSpace(n), 64)
		return err == nil && (!integer || math.Trunc(f) == f)
	}
	return false
}

func profileDate(v any) bool {
	if _, ok := v.(time.Time); ok {
		return true
	}
	if _, ok := v.(bool); ok {
		return false
	}
	if profileNumber(v, false) {
		return true
	}
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02", "2006-01-02T15:04:05", "2006-01-02 15:04:05"} {
		if _, err := time.Parse(layout, str(v)); err == nil {
			return true
		}
	}
	return false
}
