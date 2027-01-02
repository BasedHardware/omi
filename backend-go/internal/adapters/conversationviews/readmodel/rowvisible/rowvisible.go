// Package rowvisible ports Python's conversation visibility predicates (SCA-9191): which stored
// or prepared conversation rows a list or detail read may show. Every function is pure over a
// Python-shaped map and an explicit clock reading.
//
// Oracle (BasedHardware/omi backend, origin/main): database/conversations.py
// is_visible_conversation and _Scout.hidden; utils/conversations/fragment_visibility.py;
// utils/sync/bridge_pending.py; utils/conversations/home_titles.py hidden_legacy_recording;
// routers/conversations.py _assert_detail_visible.
//
// Python reads two default-on kill switches here, HOME_HIDE_BELOW_FLOOR_ROWS and
// HOME_STALE_EMPTY_CAPTURE_NOISE_ENABLED, and two wait bounds (legacyWaitBounds). No deploy
// config changes them, so this port holds their defaults. Changed in Python, the two disagree.
package rowvisible

import (
	"errors"
	"fmt"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// settlingMaxHoldSeconds and settlingRowMaxSeconds are fragment_visibility's bounds.
const (
	settlingMaxHoldSeconds = 2 * 60 * 60
	settlingRowMaxMicros   = 60 * 1_000_000
)

// ErrPythonRaises means Python's predicate raises on this row, so its request answers 500.
// Go must not serve the row. Test with errors.Is; the message names the field.
var ErrPythonRaises = errors.New("rowvisible: python raises")

// Visible is is_visible_conversation(fields, **options) over a stored document.
func Visible(fields map[string]any, o readmodel.Visibility) (bool, error) {
	if len(fields) == 0 || readmodel.Quarantined(fields) {
		return false, nil
	}
	if o.CaptureOnly && truthy(fields["v3_derived"]) {
		return false, nil
	}
	if (truthy(fields["recording"]) && !o.IncludeRecordings) || (o.HideHome && truthy(fields["home_hidden"])) {
		return false, nil
	}
	if truthy(fields["deleted"]) || fields["status"] == "failed" {
		return false, nil
	}
	if o.IncludeDiscarded {
		return true, nil
	}
	now := pyTimestamp(o.Now)
	if truthy(fields["dream_duplicate_of"]) || bridgeHidden(fields, now) {
		return false, nil
	}
	if o.Presentation && HiddenLegacyRecording(fields, o.Now) {
		return false, nil
	}
	hidden, err := settlingFragment(fields, now, o.ShowHeld)
	if err != nil || hidden {
		return false, err
	}
	return !truthy(fields["discarded"]) && !completedRuleDiscard(fields), nil
}

// ScoutHidden is _Scout.hidden: the stored-flag clauses a lean refill reads before a full row.
func ScoutHidden(fields map[string]any, includeRecordings, hideHome bool) bool {
	return readmodel.Quarantined(fields) || (truthy(fields["recording"]) && !includeRecordings) ||
		(hideHome && truthy(fields["home_hidden"])) ||
		truthy(fields["deleted"])
}

// DetailVisible is _assert_detail_visible: false where Python answers 404.
// includeDiscarded nil is an omitted query parameter.
func DetailVisible(r readmodel.Row, includeDiscarded *bool, now time.Time) (bool, error) {
	explicit := includeDiscarded != nil && *includeDiscarded
	if (bridgeHidden(r, pyTimestamp(now)) || (completedRuleDiscard(r) && !uploadedTranscript(r))) && !explicit {
		return false, nil
	}
	return Visible(r, readmodel.Visibility{
		IncludeDiscarded: includeDiscarded == nil || *includeDiscarded,
		Presentation:     true,
		Now:              now,
	})
}

// --- bridge_pending ---

// uploadedTranscript is _uploaded_transcript: a 404 on such a row makes the phone upload it again.
func uploadedTranscript(row map[string]any) bool {
	external, ok := row["external_data"].(map[string]any)
	return ok && truthy(external["from_segments_client_session_id"])
}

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
func batchRecordOwner(v any) (bool, error) {
	if err := hashable("record_lane_owner", v); err != nil {
		return false, err
	}
	return v == "batch_live_v1" || v == "batch_sync_v1", nil
}

// standInTitleProvenance is `v in STAND_IN_TITLE_PROVENANCES`.
func standInTitleProvenance(v any) (bool, error) {
	if err := hashable("structured.title_provenance", v); err != nil {
		return false, err
	}
	return v == "server_minimum" || v == "historical_minimum", nil
}

// hashable mirrors the TypeError `x in frozenset` raises for a dict or list value.
func hashable(field string, v any) error {
	switch v.(type) {
	case map[string]any, []any:
		return fmt.Errorf("%w: unhashable %s", ErrPythonRaises, field)
	}
	return nil
}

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
	waiting := (hold["held"] == true || (isBridge && truthy(bridge["target_id"]))) && d["sync_relevance"] == "keep"
	goWaiting := truthy(d["sync_batch_session_id"]) && d["sync_batch_session_id"] == d["id"] &&
		d["sync_relevance"] == nil && d["summary_due_at"] != nil
	if (!waiting && !goWaiting) ||
		d["status"] != "completed" ||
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

func settlingFragment(d map[string]any, now float64, showHeld bool) (bool, error) {
	// home_hide_below_floor_rows_enabled(): held on (package comment).
	if completedBelowFloor(d) {
		return true, nil
	}
	if userCurated(d) || (showHeld && heldForNotes(d, now)) {
		return false, nil
	}
	if truthy(d["record_projection_revision"]) || truthy(d["record_upload_failed"]) || truthy(d["record_audio_partial"]) {
		return false, nil
	}
	if d["status"] != "completed" {
		return false, nil
	}
	finished, ok := d["finished_at"].(time.Time)
	if !ok || now-pyTimestamp(finished) >= settlingMaxHoldSeconds {
		return false, nil
	}
	// Python computes both server_minimum and batch_short before it returns, so either may raise.
	serverMinimum := false
	if structured, isMap := d["structured"].(map[string]any); isMap {
		var err error
		if serverMinimum, err = standInTitleProvenance(structured["title_provenance"]); err != nil {
			return false, err
		}
	}
	batchShort := false
	if started, isTime := d["started_at"].(time.Time); isTime {
		owner, err := batchRecordOwner(d["record_lane_owner"])
		if err != nil {
			return false, err
		}
		batchShort = owner && finished.UnixMicro()-started.UnixMicro() < settlingRowMaxMicros
	}
	return serverMinimum || batchShort, nil
}

// --- home_titles.hidden_legacy_recording ---

// legacyWaitBounds returns the defaults of HOME_TRANSCRIPTION_DEADLINE_SECONDS and
// HOME_TRANSCRIPTION_MAX_AGE_SECONDS.
func legacyWaitBounds() WaitBounds {
	return WaitBounds{Closed: 2 * time.Hour, Open: 24 * time.Hour}
}

// WaitBounds is how long an empty legacy placeholder may wait for audio. Open applies while
// received audio has not closed, because it could still commit.
type WaitBounds struct{ Closed, Open time.Duration }

// ExpiredLegacyPlaceholder is home_titles.expired_legacy_placeholder: an in-progress batch row
// from before Go checkpoints whose audio never came and whose wait has run out.
func ExpiredLegacyPlaceholder(row map[string]any, now time.Time, bounds WaitBounds) bool {
	if row["go_recording_state"] != nil || row["status"] != "in_progress" || !legacyBatchOwner(row) ||
		row["has_content"] != false || row["finalization_status"] == "dead_letter" ||
		row["server_batch_audio_start"] != nil || row["server_batch_audio_end"] != nil || userCurated(row) ||
		row["summary_due_at"] != nil || !notesPending(row["structured"]) {
		return false
	}
	for _, key := range []string{
		"transcript_segments", "record_projection_revision", "record_audio_partial", "record_upload_failed",
		"record_upload_sessions", "record_admitted_at", "home_transcription_queue_observed_at", "deleted",
		"discarded", "is_locked", "sync_merged_into", "summary_output_present", "summary_completed_at",
		"sync_content_revision",
	} {
		if truthy(row[key]) {
			return false
		}
	}
	now = now.Truncate(time.Microsecond)
	var started time.Time
	for _, prefix := range []string{"home", "episode"} {
		if deadline, ok := row[prefix+"_transcription_deadline_at"].(time.Time); ok && deadline.After(now) {
			return false
		}
		if pending, ok := row[prefix+"_transcription_pending_at"].(time.Time); ok && pending.After(started) {
			started = pending
		}
	}
	bound := bounds.Closed
	if row["server_batch_audio_received"] == true && row["server_batch_audio_closed"] != true {
		bound = bounds.Open
	}
	return !started.IsZero() && now.Sub(started) >= bound
}

func legacyBatchOwner(row map[string]any) bool {
	owner := row["record_lane_owner"]
	return owner == any("batch_live_v1") || owner == any("batch_sync_v1")
}

// HiddenLegacyRecording reports a batch recording from before Go checkpoints that has no
// words or notes and nothing its owner kept. Nothing will ever fill it in.
func HiddenLegacyRecording(row map[string]any, now time.Time) bool {
	if ExpiredLegacyPlaceholder(row, now, legacyWaitBounds()) {
		return true
	}
	if truthy(row["go_recording_state"]) || row["status"] != "completed" || !legacyBatchOwner(row) ||
		truthy(row["record_projection_revision"]) || userCurated(row) || !notesPending(row["structured"]) {
		return false
	}
	segments, ok := row["transcript_segments"].([]any)
	return !ok || !slices.ContainsFunc(segments, func(item any) bool {
		segment, ok := item.(map[string]any)
		return ok && strNonBlank(segment["text"])
	})
}

// --- Python value semantics ---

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
