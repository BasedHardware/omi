package disclosure

import (
	"errors"
	"math"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

func unavailableNotice(row readmodel.Row) bool {
	_, marker := row["v3_transcript_unavailable"]
	_, revision := row["v3_transcript_unavailable_revision"]
	// The recording itself carries the same proof. Capture lists still
	// apply the ordinary recording rules, including deletion checks.
	source := row["recording"] == true && !truthy(row["v3_derived"]) &&
		!truthy(row["v3_recording_ids"]) && !truthy(row["terminal_no_derived_effects"])
	return (marker || revision) && !source
}

// Listed verifies the fixed notice in the page snapshot, before a stale
// revision or a deleted source can leave a title visible in the list.
// Other cards keep their existing visibility checks and read budget.
func (c *Cards) Listed(row readmodel.Row, b *readmodel.Budget) (bool, error) {
	if !unavailableNotice(row) {
		return true, nil
	}
	_, err := c.notice(row, b)
	if errors.Is(err, ErrHidden) {
		return false, nil
	}
	return err == nil, err
}

// A notice never falls back to the legacy text-only view or a merge
// survivor. Only the exact reciprocal claim from the original source counts.
func (c *Cards) notice(row readmodel.Row, b *readmodel.Budget) (readmodel.Row, error) {
	ids := as[[]any](row["v3_recording_ids"])
	if len(ids) != 1 || !unavailableCard(row) {
		return nil, ErrHidden
	}
	id, ok := validID(ids[0])
	if !ok || id == row["id"] {
		return nil, ErrHidden
	}
	if b != nil {
		b.Charged += 2 // source metadata and its deletion marker
		if b.Charged > b.MaxDocuments {
			return nil, readmodel.ErrBudgetExhausted
		}
	}
	if err := c.load([]string{id}, true); err != nil {
		return nil, err
	}
	src := c.sources[id]
	if src.marked || !currentUnavailableSource(row, id, src.fields) {
		return nil, ErrHidden
	}
	if b != nil && c.user == nil && src.fields["capture_time_trust"] == "untrusted" {
		b.Charged++
		if b.Charged > b.MaxDocuments {
			return nil, readmodel.ErrBudgetExhausted
		}
	}
	fields, blocked, err := c.resolve(id)
	if err != nil {
		return nil, err
	}
	if blocked || fields == nil {
		return nil, ErrHidden
	}
	claim := claims{unavailable: true, others: map[string][]map[string]any{}}
	if err = claim.add(as[string](row["id"]), fields, false); err != nil || claim.uncertain {
		return nil, ErrHidden
	}
	card, _, err := claim.project(row)
	return card, err
}

// A missing transcript is not evidence of silence. Only this fixed notice
// can be shown without lines, and only while its own source still vouches for it.
func unavailableCard(row readmodel.Row) bool {
	lines, ok := row["transcript_segments"].([]any)
	notes := as[map[string]any](row["structured"])
	_, bound := row["v3_native_manual_binding"]
	if bound || !ok || len(lines) != 0 || row["v3_derived"] != true || row["status"] != "completed" ||
		row["manual_end"] != true || row["terminal_no_derived_effects"] != true ||
		row["v3_transcript_unavailable"] != true || as[int64](row["v3_transcript_unavailable_revision"]) <= 0 ||
		notes["title"] != "Transcript unavailable" || notes["overview"] != "We couldn’t transcribe this recording." ||
		readmodel.Quarantined(row) {
		return false
	}
	for _, key := range []string{"recording", "apps_results", "discarded", "is_locked", "pre_pairing_quarantine_hold",
		"deleted", "v3_audio_erased", "v3_audio_purge_pending", "deleted_spans", "sync_merged_from", "sync_merged_into",
		"deferred", "processing_deferred", "v3_unopened", "v3_notes_written", "summary_completed_at",
		"user_title", "user_overview", "live_summary", "v3_live_summary"} {
		if truthy(row[key]) {
			return false
		}
	}
	if _, valid := validID(row["id"]); !valid {
		return false
	}
	for key, value := range notes {
		if key != "title" && key != "overview" && truthy(value) {
			return false
		}
	}
	return true
}

// Compare the original source in the same snapshot used for deletion checks.
// Never fetch its words or let another card's claim fill a gap in the link.
func currentUnavailableSource(row readmodel.Row, id string, src map[string]any) bool {
	rev := row["v3_transcript_unavailable_revision"]
	seal, ok := number(src["record_sealed_at"])
	_, ready := src["v3_native_manual_ready_revision"]
	if ready || src["id"] != id || !ok || !(seal > 0) || math.IsInf(seal, 1) || src["recording"] != true ||
		src["v3_transcript_unavailable"] != true || src["v3_transcript_unavailable_revision"] != rev ||
		src["record_upload_revision"] != rev || src["record_lane_owner"] != "batch_live_v1" ||
		src["status"] != "completed" || src["record_audio_closed"] != true {
		return false
	}
	for _, key := range []string{"deleted_spans", "sync_merged_from", "sync_merged_into", "discarded",
		"v3_manual_end", "has_content", "record_upload_sessions", "record_upload_failed",
		"record_audio_partial", "pre_pairing_quarantine_hold"} {
		if truthy(src[key]) {
			return false
		}
	}
	links := as[[]any](src["claims"])
	if len(links) != 1 {
		return false
	}
	link := as[map[string]any](links[0])
	span, err := interval(link["start"], link["end"])
	card, valid := bounds(row)
	return err == nil && valid && span.start.Equal(card.start) && span.end.Equal(card.end)
}
