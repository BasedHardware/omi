package batchconv

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"maps"
	"slices"
	"strings"
	"time"
	"unicode"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func stampStorageMetadata(codec crypt.Codec, owner string, fields, current map[string]any, now time.Time, summaryLane string) error {
	delete(fields, "episode_id")
	delete(fields, "transcription_admission")
	delete(fields, "recording_speaker_scopes_at_creation")
	structured, hasStructure := fields["structured"].(map[string]any)
	if hasStructure {
		if err := stampHome(codec, owner, fields, structured); err != nil {
			return err
		}
	}
	segments, hasSegments := fields[transcriptField].([]any)
	if hasSegments {
		fields["recording_speaker_scopes"] = speakerScopes(segments)
		if hasStructure && !truthy(fields["discarded"]) {
			fields["content_word_units"] = contentUnits(segments)
		}
	}
	for _, key := range []string{"created_at", "arrival_at", "first_week_summary", "first_week_outcome", "first_week_outcome_at"} {
		if v, ok := current[key]; ok && (key != "created_at" && key != "arrival_at" || fields[key] == nil) && v != nil {
			fields[key] = v
		}
	}
	if fields["arrival_at"] == nil && current["arrival_at"] == nil && (fields["created_at"] != nil || fields["started_at"] != nil && hasSegments) {
		fields["arrival_at"] = now
	}
	if _, has := fields["structured"]; has {
		stampSummary(fields, structured, now, summaryLane)
	}
	return nil
}

func speakerScopes(segments []any) []string {
	scopes := make(map[string]bool)
	for _, item := range segments {
		row := asMap(item)
		if scope := value[string](row, "speaker_id_scope"); scope != "" {
			scopes[scope] = true
		}
	}
	result := slices.Sorted(maps.Keys(scopes))
	if result == nil {
		return []string{}
	}
	return result
}

func contentUnits(segments []any) int {
	count := 0
	for _, item := range segments {
		row := asMap(item)
		inWord := false
		for _, char := range value[string](row, "text") {
			cjk := (char >= 0x3040 && char <= 0x30ff) || (char >= 0x3400 && char <= 0x9fff)
			word := unicode.IsLetter(char) || unicode.IsNumber(char)
			if !inWord && (word || cjk) {
				count++
			}
			inWord = word && (!cjk || inWord)
		}
	}
	return count
}

func stampHome(codec crypt.Codec, owner string, fields, structured map[string]any) error {
	if fields["started_at"] == nil && fields["recorded_start"] == nil {
		return nil
	}
	recorded := value[time.Time](fields, "recorded_start")
	if recorded.IsZero() {
		recorded = value[time.Time](fields, "started_at")
	}
	sortAt := recorded
	if sortAt.IsZero() {
		sortAt = value[time.Time](fields, "created_at")
	}
	if sortAt.IsZero() {
		return nil
	}
	display, err := json.Marshal(homeDisplay(fields, structured))
	if err != nil {
		return ErrPlan
	}
	sealed, err := codec.Seal(owner, display)
	if err != nil {
		return err
	}
	version := make([]byte, 16)
	if _, err := rand.Read(version); err != nil {
		return err
	}
	version[6], version[8] = (version[6]&0x0f)|0x40, (version[8]&0x3f)|0x80
	fields["home_display"], fields["home_display_version"] = sealed, hex.EncodeToString(version)
	fields["home_sort_at"], fields["home_started_at"] = sortAt, nil
	if !recorded.IsZero() {
		fields["home_started_at"] = recorded
	}
	fields["home_projection_schema"], fields["home_has_tasks"] = 1, truthy(structured["action_items"])
	return nil
}

func homeDisplay(fields, structured map[string]any) map[string]any {
	title := value[string](fields, "user_title")
	if title == "" {
		title = value[string](structured, "title")
	}
	preview := value[string](structured, "gist")
	if preview == "" {
		preview = value[string](structured, "overview")
	}
	if truthy(fields["home_content_invalidated"]) {
		title, preview = value[string](fields, "user_title"), ""
	}
	if truthy(fields["is_locked"]) {
		title, preview = "", ""
	}
	return map[string]any{
		"schema": 1, "title": limitRunes(title, 240), "emoji": limitRunes(value[string](structured, "emoji"), 32),
		"preview": limitRunes(preview, 320), "summary_available": preview != "", "notes_pending": notesPending(structured),
	}
}

func notesPending(structured map[string]any) bool {
	title := strings.ToLower(strings.TrimSpace(value[string](structured, "title")))
	switch title {
	case "", "untitled", "untitled conversation", "untitled memory", "unknown", "n/a", "none":
	default:
		return false
	}
	return !summaryPresent(structured) && strings.TrimSpace(value[string](structured, "gist")) == "" &&
		!truthy(structured["events"]) && !truthy(structured["action_items"])
}

func limitRunes(text string, n int) string {
	if r := []rune(text); len(r) > n {
		return string(r[:n])
	}
	return text
}

func summaryPresent(structured map[string]any) bool {
	if strings.TrimSpace(value[string](structured, "overview")) != "" {
		return true
	}
	for _, raw := range value[[]any](structured, "sections") {
		section := asMap(raw)
		if strings.TrimSpace(value[string](section, "body_markdown")) != "" {
			return true
		}
	}
	return false
}

func stampSummary(fields, structured map[string]any, now time.Time, lane string) {
	present := summaryPresent(structured)
	fields["summary_output_present"] = present
	if present || value[string](structured, "title_provenance") != "server_minimum" {
		return
	}
	fields["summary_title_provenance"] = "server_minimum"
	if summaryWaived(fields) {
		fields["summary_due_at"] = nil
		if truthy(fields["discarded"]) {
			fields["summary_discard_receipted"] = true
		}
		return
	}
	seconds := float64(now.UnixMicro()) / 1e6
	if truthy(fields["summary_discard_receipted"]) {
		fields["summary_first_pending_at"], fields["summary_due_at"] = seconds, seconds+120
		fields["summary_discard_receipted"] = false
	}
	setDefault(fields, "summary_first_pending_at", seconds)
	setDefault(fields, "summary_due_at", numeric(fields["summary_first_pending_at"])+120)
	setDefault(fields, "summary_lane", lane)
}

func summaryWaived(fields map[string]any) bool {
	blocked := value[string](fields, "summary_blocked_reason")
	return fields["processing_tier"] == "historical" || blocked == "empty_output_exhausted" ||
		blocked == "empty_output_lifetime_exhausted" || truthy(fields["discarded"]) ||
		isPrePairingQuarantined(fields) || truthy(fields["terminal_no_derived_effects"])
}

func setDefault(fields map[string]any, key string, value any) {
	if _, exists := fields[key]; !exists {
		fields[key] = value
	}
}

func numeric(raw any) float64 {
	switch n := raw.(type) {
	case int64:
		return float64(n)
	case float64:
		return n
	default:
		return 0
	}
}
