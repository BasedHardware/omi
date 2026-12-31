package conversationviews

import (
	"crypto/sha256"
	"fmt"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// Only authenticated owner reads may carry a local display projection.
func (row storedDetail) ownerFields(d *Detail, wait captureWait) {
	if d.Locked {
		return
	}
	if row.recordingIDs != nil {
		d.Stored = map[string]any{"v3_recording_ids": row.recordingIDs}
	}
	d.CaptureCoverage = row.coverage
	d.SummaryRetryable = row.retryable
	d.SummaryFailed = !row.curated() && (wait.failed || row.retryable != nil && *row.retryable)
	if row.client != nil && d.Protection != "enhanced" {
		d.ClientProcessing = clientProjection(row.client, d.Segments)
	}
}

func publicCoverage(fields map[string]any) string {
	evidence, hasEvidence := fields["capture_evidence"].(map[string]any)
	for _, raw := range []any{evidence["coverage"], fields["capture_coverage"]} {
		switch raw {
		case "incomplete":
			lifetime, hasLifetime := evidence["lifetime"].(map[string]any)
			conflicts, ok := evidence["conflicts"].([]any)
			if hasEvidence && hasLifetime && evidence["coverage"] == "incomplete" && evidence["proof"] == "committed_transcript_v1" && lifetime["complete"] == true &&
				(evidence["conflicts"] == nil || ok && len(conflicts) == 0 || evidence["conflicts"] == int64(0)) {
				return "mapped"
			}
			return "incomplete"
		case "mapped":
			return "mapped"
		case "unknown":
			return "unknown"
		}
	}
	return ""
}

func sameScope(a, b *string) bool {
	return a == b || a != nil && b != nil && *a == *b
}

// Python transcript_hash v5 binds attribution and text, excluding timings.
func boundTranscript(segments []Segment, digest string) bool {
	h := sha256.New()
	var scope *string
	seen := false
	for _, s := range segments {
		person := valueOr(s.PersonID, "")
		if strings.TrimSpace(s.Text) != s.Text || strings.TrimSpace(s.Speaker) != s.Speaker || strings.TrimSpace(person) != person {
			return false
		}
		if !s.IsUser && person == "" {
			if seen && !sameScope(scope, s.IDScope) {
				return false
			}
			seen, scope = true, s.IDScope
		}
		speaker := s.Speaker
		if speaker == "" {
			speaker = "SPEAKER_00"
		}
		user := "N"
		if s.IsUser {
			user = "Y"
		}
		for _, v := range []string{speaker, strconv.Itoa(s.SpeakerID), user, person, s.Text} {
			if _, err := fmt.Fprintf(h, "%d\n%s", len(v), v); err != nil {
				return false
			}
		}
	}
	return digest == fmt.Sprintf("%x", h.Sum(nil))
}

type projectionFields map[string]any

func projectionObject(raw any, keys ...string) projectionFields {
	m, ok := raw.(map[string]any)
	if !ok {
		return nil
	}
	for k := range m {
		if !slices.Contains(keys, k) {
			return nil
		}
	}
	return m
}

func (m projectionFields) text(k string, limit int, required bool) bool {
	v, ok := m[k]
	if !ok {
		return !required
	}
	s, ok := v.(string)
	return ok && utf8.RuneCountInString(s) <= limit && (!required || strings.TrimSpace(s) != "")
}

func (m projectionFields) stamp(k string) bool {
	switch v := m[k].(type) {
	case time.Time:
		return !v.IsZero()
	case string:
		_, err := time.Parse(time.RFC3339Nano, v)
		return err == nil
	}
	return false
}

func (m projectionFields) list(k string, limit int, valid func(any) bool) bool {
	raw, exists := m[k]
	if !exists {
		return true
	}
	list, ok := raw.([]any)
	if !ok || len(list) > limit {
		return false
	}
	for _, item := range list {
		if !valid(item) {
			return false
		}
	}
	return true
}

// A rejected projection never rejects its parent conversation.
func clientProjection(raw any, segments []Segment) map[string]any {
	p := projectionObject(raw, "schema_version", "transcript_sha256", "structure", "action_items", "provenance")
	digest, ok := p["transcript_sha256"].(string)
	if !ok || p["schema_version"] != int64(1) || !boundTranscript(segments, digest) {
		return nil
	}
	source := projectionObject(p["provenance"], "model_id", "runtime", "device_class", "generated_at")
	if !source.text("model_id", 120, true) || !source.text("runtime", 60, true) || !source.text("device_class", 60, true) || !source.stamp("generated_at") {
		return nil
	}
	note := projectionObject(p["structure"], "title", "overview", "emoji", "category", "sections", "events")
	if !note.text("title", 120, true) || !note.text("overview", 4000, false) || !note.text("emoji", 8, false) {
		return nil
	}
	if cat, ok := note["category"]; ok && category(cat) == nil {
		return nil
	}
	if !note.list("sections", 12, func(v any) bool {
		s := projectionObject(v, "heading", "body_markdown")
		return s.text("heading", 120, true) && s.text("body_markdown", 4000, true)
	}) || !note.list("events", 12, func(v any) bool {
		e := projectionObject(v, "title", "description", "start", "duration")
		n, valid := e["duration"].(int64)
		return valid && n >= 1 && n <= 1440 && e.stamp("start") && e.text("title", 200, true) && e.text("description", 1000, false)
	}) || !p.list("action_items", 25, func(v any) bool {
		a := projectionObject(v, "description", "completed")
		_, exists := a["completed"]
		_, ok := a["completed"].(bool)
		return a.text("description", 500, true) && (!exists || ok)
	}) {
		return nil
	}
	return p
}
