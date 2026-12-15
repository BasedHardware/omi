package detailread

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"maps"
	"math"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// liveSummaryTarget is utils/conversations/v3/policy.py live_summary_target.
func liveSummaryTarget(row readmodel.Row) bool {
	_, started := row["started_at"].(time.Time)
	_, finished := row["finished_at"].(time.Time)
	level := asString(row["data_protection_level"])
	if row["v3_derived"] != true || row["status"] != "in_progress" || !started || !finished ||
		level == "private" || level == "e2ee" {
		return false
	}
	for _, key := range []string{"recording", "discarded", "deleted", "is_locked", "home_hidden", "sync_merged_into"} {
		if truthy(row[key]) {
			return false
		}
	}
	return true
}

// readLiveSummary is read_live_summary(exact=False): the encrypted live preview, served only
// while its fingerprint still matches the covered transcript prefix.
func readLiveSummary(c crypt.Codec, owner string, row readmodel.Row) map[string]any {
	cached, ok := row["v3_live_summary"].(map[string]any)
	if !ok || !liveSummaryTarget(row) {
		return nil
	}
	count, isInt := pyInt(cached["segments"])
	coverage, isTime := cached["coverage"].(time.Time)
	ciphertext, isString := cached["ciphertext"].(string)
	finished := asTime(row["finished_at"])
	if !isInt || count < 1 || !isTime || !isString || micros(coverage) > micros(finished) {
		return nil
	}
	segments, ok := listOrEmpty(row["transcript_segments"])
	if !ok || int64(len(segments)) < count {
		return nil
	}
	covered := make(readmodel.Row, len(row))
	maps.Copy(covered, row)
	covered["transcript_segments"] = segments[:count]
	covered["finished_at"] = coverage
	if !coverRecordings(cached, row, covered) {
		return nil
	}
	if input, ok := liveFingerprint(covered); !ok || cached["input"] != any(input) {
		return nil
	}
	if int64(len(segments)) > count && !strictLiveAppend(covered, row) {
		return nil
	}
	structured := openStructured(c, owner, ciphertext)
	if structured == nil {
		return nil
	}
	return map[string]any{"structured": structured, "summary_covers_through": coverage}
}

// coverRecordings applies recording_count: the covered prefix of v3_recording_ids.
func coverRecordings(cached map[string]any, row, covered readmodel.Row) bool {
	raw, present := cached["recording_count"]
	if !present || raw == nil {
		return true
	}
	ids, isList := row["v3_recording_ids"].([]any)
	n, isInt := pyInt(raw)
	if !isList || !isInt || n <= 0 || n > int64(len(ids)) {
		return false
	}
	covered["v3_recording_ids"] = ids[:n]
	return true
}

// openStructured is decrypt, then json.loads to a dict that summary_delivery.present accepts.
// Python's decrypt returns its input on any failure, which read_live_summary treats as absent.
func openStructured(c crypt.Codec, owner, ciphertext string) map[string]any {
	if ciphertext == "" {
		return nil
	}
	plain, err := c.Open(owner, ciphertext)
	if err != nil || !utf8.Valid(plain) || string(plain) == ciphertext {
		return nil
	}
	decoder := json.NewDecoder(bytes.NewReader(plain))
	decoder.UseNumber()
	var value any
	if decoder.Decode(&value) != nil || decoder.More() {
		return nil
	}
	structured, ok := pyNumbers(value).(map[string]any)
	if !ok || !presentSummary(structured) {
		return nil
	}
	return structured
}

// pyNumbers turns json.Number into what json.loads makes: int without a fraction or exponent,
// else float.
func pyNumbers(v any) any {
	switch x := v.(type) {
	case json.Number:
		if !strings.ContainsAny(string(x), ".eE") {
			if n, err := x.Int64(); err == nil {
				return n
			}
		}
		f, err := x.Float64()
		if err != nil && !math.IsInf(f, 0) {
			return string(x)
		}
		return f
	case []any:
		for i := range x {
			x[i] = pyNumbers(x[i])
		}
		return x
	case map[string]any:
		for k := range x {
			x[k] = pyNumbers(x[k])
		}
		return x
	default:
		return v
	}
}

// presentSummary is utils/conversations/summary_delivery.py present.
func presentSummary(structured map[string]any) bool {
	if overview, ok := structured["overview"].(string); ok && pyStrip(overview) != "" {
		return true
	}
	for _, section := range asList(structured["sections"]) {
		if body, ok := field(section, "body_markdown").(string); ok && pyStrip(body) != "" {
			return true
		}
	}
	return false
}

// liveFingerprint is _live_summary_fingerprint: sha256 of json.dumps(sort_keys=True,
// default=str) over the live scope and processing_hash.
func liveFingerprint(row readmodel.Row) (string, bool) {
	scope := map[string]any{}
	for _, key := range []string{
		"id", "created_at", "started_at", "v3_recording_ids", "kind", "language",
		"uses_custom_stt", "source", "data_protection_level", "private_cloud_sync_enabled",
	} {
		scope[key] = row[key]
	}
	scope["user_corrections"] = orEmptyList(row["user_corrections"])
	speech, ok := processingHash(row)
	if !ok {
		return "", false
	}
	return sha256JSON(map[string]any{"scope": scope, "speech": speech})
}

// processingHash is conversations_v3_processing.py processing_hash.
func processingHash(row readmodel.Row) (string, bool) {
	kind := row["kind"]
	if !truthy(kind) {
		kind = "conversation"
	}
	evidence := map[string]any{
		"segments":   orEmptyList(row["transcript_segments"]),
		"manual_end": truthy(row["manual_end"]),
		"kind":       kind,
	}
	if binding := row["v3_native_manual_binding"]; truthy(binding) {
		evidence["v3_native_manual_binding"] = binding
	}
	return sha256JSON(evidence)
}

func sha256JSON(v any) (string, bool) {
	var b strings.Builder
	if !pyDumps(&b, v) {
		return "", false
	}
	sum := sha256.Sum256([]byte(b.String()))
	return hex.EncodeToString(sum[:]), true
}

// strictLiveAppend is _strict_live_append(covered, row). Its scope and prefix comparisons hold
// by construction here: covered is row with the transcript, finished_at and recording ids cut
// to a prefix of row's own values, so only the time and the appended segments can refuse.
func strictLiveAppend(frozen, current readmodel.Row) bool {
	coverage, finished, started := asTime(frozen["finished_at"]), asTime(current["finished_at"]), asTime(frozen["started_at"])
	if micros(finished) <= micros(coverage) {
		return false
	}
	before, after := asList(frozen["transcript_segments"]), asList(current["transcript_segments"])
	boundary := float64(micros(coverage)-micros(started)) / 1e6
	for _, segment := range before {
		end, ok := finiteNumber(field(segment, "end"))
		if !ok {
			return false
		}
		boundary = max(boundary, end)
	}
	for _, segment := range after[len(before):] {
		start, okStart := finiteNumber(field(segment, "start"))
		end, okEnd := finiteNumber(field(segment, "end"))
		if !okStart || !okEnd || boundary > start || start > end || end <= boundary {
			return false
		}
	}
	return true
}

func field(v any, key string) any {
	return asMap(v)[key]
}

// finiteNumber accepts what `type(x) in (int, float) and math.isfinite(x)` accepts.
func finiteNumber(v any) (float64, bool) {
	switch x := v.(type) {
	case int64:
		return float64(x), true
	case int:
		return float64(x), true
	case float64:
		return x, !math.IsNaN(x) && !math.IsInf(x, 0)
	default:
		return 0, false
	}
}

// pyInt accepts what `type(x) is int` accepts.
func pyInt(v any) (int64, bool) {
	switch x := v.(type) {
	case int64:
		return x, true
	case int:
		return int64(x), true
	default:
		return 0, false
	}
}

// micros is a Python datetime's resolution: comparisons and arithmetic drop nanoseconds.
func micros(t time.Time) int64 { return t.UnixMicro() }

// listOrEmpty is `x or []` where a list is required.
func listOrEmpty(v any) ([]any, bool) {
	if !truthy(v) {
		return []any{}, true
	}
	list, ok := v.([]any)
	return list, ok
}

func orEmptyList(v any) any {
	if !truthy(v) {
		return []any{}
	}
	return v
}

// redactLegacyLiveRecap is render.py redact_legacy_live_recap_sections.
func redactLegacyLiveRecap(conv readmodel.Row) {
	if conv["v3_derived"] != true || conv["status"] != "in_progress" || !truthy(conv["summary_covers_through"]) ||
		conv["v3_notes_written"] == true || truthy(conv["notes_written_at"]) {
		return
	}
	structured, ok := conv["structured"].(map[string]any)
	if !ok {
		return
	}
	sections, ok := structured["sections"].([]any)
	if !ok || !anySectionBody(sections) {
		return
	}
	kept := make(map[string]any, len(structured))
	for k, v := range structured {
		if k != "sections" && k != "note_claims" {
			kept[k] = v
		}
	}
	conv["structured"] = kept
}

func anySectionBody(sections []any) bool {
	for _, section := range sections {
		if fields, ok := section.(map[string]any); ok && truthy(fields["body_markdown"]) {
			return true
		}
	}
	return false
}
