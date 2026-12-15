// Package rowvisible ports Python's conversation visibility predicates (SCA-9191): which stored
// or prepared conversation rows a list or detail read may show. Every function is pure over a
// Python-shaped map and an explicit clock reading.
//
// Oracle (BasedHardware/omi backend, origin/main): database/conversations.py
// is_visible_conversation and _Scout.hidden; utils/conversations/fragment_visibility.py;
// utils/sync/bridge_pending.py; utils/conversations/transcribing_hold.py applies(stored=True);
// routers/conversations.py _assert_detail_visible.
//
// Python reads four default-on kill switches here: HOME_HIDE_BELOW_FLOOR_ROWS,
// HOME_TRANSCRIPTION_PRESENTATION_GATE, HOME_TRANSCRIPTION_SEAL_WAIT_ENABLED and
// HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED. backend/deploy/runtime_env.yaml sets none of them off,
// so this port holds all four on. A switch turned off in Python makes the two disagree.
package rowvisible

import (
	"regexp"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// settlingMaxHoldSeconds and settlingRowMaxSeconds are fragment_visibility's bounds.
const (
	settlingMaxHoldSeconds = 2 * 60 * 60
	settlingRowMaxMicros   = 60 * 1_000_000
)

// Visible is is_visible_conversation(fields, **options) over a stored document.
func Visible(fields map[string]any, o readmodel.Visibility) bool {
	if len(fields) == 0 {
		return false
	}
	if o.CaptureOnly && truthy(fields["v3_derived"]) {
		return false
	}
	if (truthy(fields["recording"]) && !o.IncludeRecordings) || (o.HideHome && truthy(fields["home_hidden"])) {
		return false
	}
	if truthy(fields["deleted"]) || fields["status"] == "failed" {
		return false
	}
	if !o.IncludeDiscarded {
		now := pyTimestamp(o.Now)
		if truthy(fields["dream_duplicate_of"]) ||
			bridgeHidden(fields, now) ||
			(settlingFragment(fields, now, o.ShowHeld) && (!o.Presentation || !transcribingHold(fields))) ||
			truthy(fields["discarded"]) ||
			completedRuleDiscard(fields) {
			return false
		}
	}
	return true
}

// ScoutHidden is _Scout.hidden: the stored-flag clauses a lean refill reads before a full row.
func ScoutHidden(fields map[string]any, includeRecordings, hideHome bool) bool {
	return (truthy(fields["recording"]) && !includeRecordings) ||
		(hideHome && truthy(fields["home_hidden"])) ||
		truthy(fields["deleted"])
}

// DetailVisible is _assert_detail_visible: false where Python answers 404.
// includeDiscarded nil is an omitted query parameter.
func DetailVisible(r readmodel.Row, includeDiscarded *bool, now time.Time) bool {
	explicit := includeDiscarded != nil && *includeDiscarded
	if (bridgeHidden(r, pyTimestamp(now)) || completedRuleDiscard(r)) && !explicit {
		return false
	}
	return Visible(r, readmodel.Visibility{
		IncludeDiscarded: includeDiscarded == nil || *includeDiscarded,
		Presentation:     true,
		Now:              now,
	})
}

// --- bridge_pending ---

func bridgeHidden(row map[string]any, now float64) bool {
	state, ok := row["sync_bridge_pending"].(map[string]any)
	if !ok || userCurated(row) {
		return false
	}
	deadline, ok := pyNumber(state["expires_at"], true)
	return ok && deadline > now
}

// --- fragment_visibility ---

// batchRecordOwner is `v in BATCH_RECORD_OWNERS`.
func batchRecordOwner(v any) bool { return v == "batch_live_v1" || v == "batch_sync_v1" }

// standInTitleProvenance is `v in STAND_IN_TITLE_PROVENANCES`.
func standInTitleProvenance(v any) bool { return v == "server_minimum" || v == "historical_minimum" }

func ruleDiscardReason(v any) bool {
	return v == "no_content_words" || v == "filler_only" || v == "mic_check" || v == "empty_transcript"
}

func userCurated(d map[string]any) bool {
	return truthy(d["sync_relevance_user_kept"]) || truthy(d["has_photos"]) || truthy(d["photos"]) ||
		truthy(d["user_title"]) || truthy(d["starred"]) || truthy(d["folder_user_set"])
}

func relevanceDiscarded(d map[string]any) bool {
	decision, ok := d["relevance_decision"].(map[string]any)
	return truthy(d["discarded"]) || (ok && decision["verdict"] == "discard" && !userCurated(d))
}

func ruleDiscardDecision(v any) bool {
	decision, ok := v.(map[string]any)
	if !ok || decision["verdict"] != "discard" || decision["decided_by"] != "rule" {
		return false
	}
	return ruleDiscardReason(decision["reason"])
}

func completedRuleDiscard(d map[string]any) bool {
	return len(d) > 0 && d["status"] == "completed" && !userCurated(d) && ruleDiscardDecision(d["relevance_decision"])
}

func completedBelowFloor(d map[string]any) bool {
	decision, ok := d["relevance_decision"].(map[string]any)
	return d["status"] == "completed" && !userCurated(d) &&
		(d["summary_blocked_reason"] == "content_below_floor" || (ok && decision["reason"] == "content_below_floor"))
}

func heldForNotes(d map[string]any, now float64) bool {
	hold, isHold := d["sync_processing_hold"].(map[string]any)
	if !isHold {
		hold = map[string]any{}
	}
	bridge, isBridge := d["sync_bridge_pending"].(map[string]any)
	waiting := hold["held"] == true || (isBridge && truthy(bridge["target_id"]))
	if !waiting ||
		d["status"] != "completed" ||
		d["sync_relevance"] != "keep" ||
		!truthy(d["has_content"]) ||
		truthy(d["deleted"]) ||
		truthy(d["sync_merged_into"]) ||
		truthy(d["recording"]) ||
		truthy(d["v3_derived"]) ||
		truthy(d["summary_blocked_reason"]) ||
		truthy(d["summary_output_present"]) ||
		truthy(d["summary_completed_at"]) ||
		relevanceDiscarded(d) ||
		ruleDiscardDecision(d["relevance_decision"]) ||
		completedBelowFloor(d) {
		return false
	}
	// Python: _epoch(last_content_at) or _epoch(finished_at); a 0.0 epoch falls through.
	anchor, ok := epoch(hold["last_content_at"])
	if !ok || anchor == 0 {
		anchor, ok = epoch(d["finished_at"])
	}
	return ok && now-anchor < settlingMaxHoldSeconds
}

func settlingFragment(d map[string]any, now float64, showHeld bool) bool {
	// home_hide_below_floor_rows_enabled(): held on (package comment).
	if completedBelowFloor(d) {
		return true
	}
	if userCurated(d) || (showHeld && heldForNotes(d, now)) {
		return false
	}
	if truthy(d["record_projection_revision"]) || truthy(d["record_upload_failed"]) || truthy(d["record_audio_partial"]) {
		return false
	}
	if d["status"] != "completed" {
		return false
	}
	finished, ok := d["finished_at"].(time.Time)
	if !ok || now-pyTimestamp(finished) >= settlingMaxHoldSeconds {
		return false
	}
	if structured, isMap := d["structured"].(map[string]any); isMap && standInTitleProvenance(structured["title_provenance"]) {
		return true
	}
	started, ok := d["started_at"].(time.Time)
	return ok && batchRecordOwner(d["record_lane_owner"]) && finished.UnixMicro()-started.UnixMicro() < settlingRowMaxMicros
}

// --- transcribing_hold.applies(stored=True) ---

func transcribingHold(row map[string]any) bool {
	segments, isList := row["transcript_segments"].([]any)
	hasTranscript := isList && len(segments) > 0
	// home_transcription_presentation_gate_enabled(): held on.
	if row["status"] != "completed" || !batchRecordOwner(row["record_lane_owner"]) || truthy(row["record_projection_revision"]) || hasTranscript {
		return false
	}
	_, home := row["home_transcription_deadline_at"].(time.Time)
	// seal_wait_enabled() and home_transcription_queue_hold_enabled(): held on.
	_, episode := row["episode_transcription_deadline_at"].(time.Time)
	if !home && !episode {
		return false
	}
	if strNonBlank(row["user_title"]) {
		return false
	}
	structured := row["structured"]
	if !truthy(structured) {
		structured = map[string]any{}
	}
	return untitledPending(structured)
}

// --- home_titles and summary_quality ---

func untitledPending(structured any) bool {
	var title any
	if m, ok := structured.(map[string]any); ok {
		title = m["title"]
	}
	return !strNonBlank(title) || notesPending(structured)
}

func notesPending(structured any) bool {
	m, ok := structured.(map[string]any)
	if !ok {
		return true
	}
	if validTitle(m["title"]) != "" {
		return false
	}
	if safeBodyNonBlank(m["overview"]) || safeBodyNonBlank(m["gist"]) {
		return false
	}
	if sections, ok := m["sections"].([]any); ok {
		for _, s := range sections {
			if section, ok := s.(map[string]any); ok && safeBodyNonBlank(section["body_markdown"]) {
				return false
			}
		}
	}
	return !truthy(m["action_items"]) && !truthy(m["events"])
}

// pySpace is Python's str.isspace() set, which re's \s and str.strip() use (Python 3.11).
const pySpace = `\t\n\v\f\r\x{1c}-\x{1f} \x{85}\x{a0}\x{1680}\x{2000}-\x{200a}\x{2028}\x{2029}\x{202f}\x{205f}\x{3000}`

// Python's \b is Unicode-aware; Go's is ASCII. Each \b in the oracle's patterns sits beside a
// letter, so it becomes a consumed non-word character or a text edge. That is exact for a
// yes-or-no search. Python's \w is letters, numbers and _ (checked over every code point).
const (
	wordEdgeBefore = `(?:^|[^\p{L}\p{N}_])`
	wordEdgeAfter  = `(?:$|[^\p{L}\p{N}_])`
)

var (
	mechanics = regexp.MustCompile(`(?i)` + wordEdgeBefore + `(?:` +
		`missing from (?:the )?transcript(?:[.!?]|$)|` +
		`(?:not|never) (?:in|captured in|present in) (?:the )?transcript(?:[.!?]|$)|` +
		`^(?:(?:the |this |our )?transcript (?:is |was |remains )?` +
		`(?:missing|unavailable|incomplete|empty)|missing transcript)[.!]?$|` +
		`^(?:this |the |our )?(?:audio|capture|recording|transcription) ` +
		`(?:is |was |remains )?(?:missing|unavailable|pending|incomplete)[.!]?$|` +
		`(?:audio gaps?|pipeline failures?) (?:prevent|preclude) (?:a |the )?(?:recap|summary|notes)` + wordEdgeAfter + `|` +
		`^(?:still|awaiting|pending|finishing) (?:processing|transcription) (?:the |this |our )?` +
		`(?:recording|capture|audio|transcript)[.!]?$|` +
		`(?:no|insufficient|without) (?:usable )?(?:transcript|audio|recording) (?:evidence |content )?` +
		`(?:is available|to (?:summarize|recap)|for (?:a |the )?(?:summary|recap)))`)
	metaNarration = regexp.MustCompile(`(?i)` + wordEdgeBefore +
		`(?:(?:a |the )?(?:speaker discusses|conversation covers)|episode notes.*continue)` + wordEdgeAfter)
	japaneseMechanics = regexp.MustCompile(
		`(?:文字起こし|書き起こし|録音|音声)(?:が|は)(?:ない|無い|ありません|不足|利用でき|存在しない)` +
			`[^。！？\n]{0,45}(?:要約でき|まとめられ|内容を確認でき)|` +
			`^(?:文字起こし|書き起こし|録音|音声)(?:が|は)(?:ありません|利用できません|欠落しています)[。！]?$`)
	placeholder = regexp.MustCompile(`(?i)^(?:[\-—–….*` + pySpace + `]+|(?:new|unknown) moment.*|untitled|none|null|` +
		`in progress|processing[.…]*|transcribing[.…]*|writing notes[.…]*|conversation|talking|` +
		`discussion notes|discussion \p{Nd}+)$`)
	spaceRun = regexp.MustCompile(`[` + pySpace + `]+`)
)

func captureAvailability(value string) bool {
	for _, part := range sentences(value, true) {
		part = strings.TrimLeft(pyStrip(part), "-*• ")
		if mechanics.MatchString(part) || japaneseMechanics.MatchString(part) {
			return true
		}
	}
	return false
}

func safeText(value any) string {
	s, ok := value.(string)
	if !ok {
		return ""
	}
	text := pyStrip(s)
	if captureAvailability(text) || metaNarration.MatchString(text) {
		return ""
	}
	return text
}

func validTitle(value any) string {
	text := pyStrip(spaceRun.ReplaceAllString(safeText(value), " "))
	if text == "" || placeholder.MatchString(text) {
		return ""
	}
	return text
}

// safeBodyNonBlank is bool(safe_body(value).strip()).
func safeBodyNonBlank(value any) bool {
	s, ok := value.(string)
	if !ok {
		return false
	}
	if !captureAvailability(s) && !metaNarration.MatchString(s) {
		return pyStrip(s) != ""
	}
	for _, line := range splitlines(s) {
		for _, part := range sentences(line, false) {
			if safeText(part) == "" {
				continue
			}
			if p := pyStrip(part); p != "-" && p != "*" && p != "•" {
				return true
			}
		}
	}
	return false
}

// sentences is re.split(r'\n|(?<=[.!?])\s+(?=[A-Z])|(?<=[。！？])', s), without the "\n"
// alternative when newline is false. Empty parts may differ from Python's; every caller skips them.
func sentences(s string, newline bool) []string {
	var parts []string
	start := 0
	var prev rune
	for i := 0; i < len(s); {
		r, size := utf8.DecodeRuneInString(s[i:])
		switch {
		case newline && r == '\n':
			parts = append(parts, s[start:i])
			start = i + size
		case (prev == '.' || prev == '!' || prev == '?') && isPySpace(r):
			j := i
			for j < len(s) {
				rj, sj := utf8.DecodeRuneInString(s[j:])
				if !isPySpace(rj) {
					break
				}
				j += sj
			}
			if j < len(s) && s[j] >= 'A' && s[j] <= 'Z' {
				parts = append(parts, s[start:i])
				start = j
				prev = ' '
				i = j
				continue
			}
		case prev == '。' || prev == '！' || prev == '？':
			parts = append(parts, s[start:i])
			start = i
		}
		prev = r
		i += size
	}
	return append(parts, s[start:])
}

// splitlines is Python's str.splitlines() without line ends.
func splitlines(s string) []string {
	var lines []string
	start := 0
	for i := 0; i < len(s); {
		r, size := utf8.DecodeRuneInString(s[i:])
		switch r {
		case '\n', '\v', '\f', '\x1c', '\x1d', '\x1e', '\x85', ' ', ' ':
			lines = append(lines, s[start:i])
			start = i + size
		case '\r':
			lines = append(lines, s[start:i])
			if i+1 < len(s) && s[i+1] == '\n' {
				size++
			}
			start = i + size
		}
		i += size
	}
	if start < len(s) {
		lines = append(lines, s[start:])
	}
	return lines
}

// --- Python value semantics ---

func isPySpace(r rune) bool {
	switch {
	case r >= '\t' && r <= '\r', r >= 0x1c && r <= 0x20, r == 0x85, r == 0xa0, r == 0x1680,
		r >= 0x2000 && r <= 0x200a, r == 0x2028, r == 0x2029, r == 0x202f, r == 0x205f, r == 0x3000:
		return true
	}
	return false
}

func pyStrip(s string) string { return strings.TrimFunc(s, isPySpace) }

// strNonBlank is bool(str(value or ”).strip()).
func strNonBlank(value any) bool {
	if s, ok := value.(string); ok {
		return pyStrip(s) != ""
	}
	return truthy(value)
}

// truthy is Python's bool() over the values docstore decodes.
func truthy(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case int64:
		return x != 0
	case int:
		return x != 0
	case float64:
		return x != 0
	case string:
		return x != ""
	case []byte:
		return len(x) > 0
	case []any:
		return len(x) > 0
	case map[string]any:
		return len(x) > 0
	default:
		return true
	}
}

// pyNumber is isinstance(v, (int, float)); bool is an int in Python unless excluded.
func pyNumber(v any, boolIsInt bool) (float64, bool) {
	switch x := v.(type) {
	case int64:
		return float64(x), true
	case int:
		return float64(x), true
	case float64:
		return x, true
	case bool:
		if !boolIsInt {
			return 0, false
		}
		if x {
			return 1, true
		}
		return 0, true
	}
	return 0, false
}

// epoch is fragment_visibility._epoch: a datetime's timestamp, or a number that is not a bool.
func epoch(v any) (float64, bool) {
	if t, ok := v.(time.Time); ok {
		return pyTimestamp(t), true
	}
	return pyNumber(v, false)
}

// pyTimestamp is datetime.timestamp(): microseconds over 1e6.
func pyTimestamp(t time.Time) float64 { return float64(t.UnixMicro()) / 1e6 }
