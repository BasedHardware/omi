package disclosure

import (
	"errors"
	"math"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

func noticeFixture() (readmodel.Row, *memory) {
	start := time.Unix(100, 0)
	end := start.Add(time.Minute)
	card := readmodel.Row{
		"id": "card", "started_at": start, "finished_at": end, "v3_recording_ids": []any{"rec"},
		"v3_derived": true, "manual_end": true, "terminal_no_derived_effects": true, "status": "completed",
		"v3_transcript_unavailable": true, "v3_transcript_unavailable_revision": int64(4),
		"transcript_segments": []any{}, "structured": map[string]any{
			"title": "Transcript unavailable", "overview": "We couldn’t transcribe this recording.", "events": []any{},
		},
	}
	rec := map[string]any{
		"id": "rec", "recording": true, "status": "completed", "record_audio_closed": true,
		"record_lane_owner": "batch_live_v1", "record_upload_revision": int64(4), "record_sealed_at": int64(160),
		"v3_transcript_unavailable": true, "v3_transcript_unavailable_revision": int64(4),
		"claims": []any{map[string]any{"conversation_id": "card", "start": start, "end": end}},
	}
	return card, &memory{docs: map[string]map[string]any{"conversations/rec": rec}}
}

func TestUnavailableRequiresCurrentProof(t *testing.T) {
	for _, tc := range []struct {
		row, key string
		value    any
	}{
		{"card", "v3_recording_ids", nil}, {"card", "v3_recording_ids", []any{"rec", "rec"}},
		{"card", "recording", true}, {"card", "v3_derived", false}, {"card", "terminal_no_derived_effects", false},
		{"card", "manual_end", false}, {"card", "status", "processing"}, {"card", "deferred", true},
		{"card", "v3_native_manual_binding", nil}, {"source", "v3_native_manual_ready_revision", nil},
		{"card", "user_title", "other"}, {"card", "user_overview", "other"},
		{"card", "live_summary", "other"}, {"card", "v3_live_summary", "other"},
		{"card", "v3_unopened", true}, {"card", "processing_deferred", true}, {"card", "v3_notes_written", true},
		{"card", "v3_transcript_unavailable", false}, {"card", "v3_transcript_unavailable_revision", float64(4)},
		{"card", "apps_results", []any{"notes"}}, {"card", "transcript_segments", []any{"unexpected"}},
		{"card", "transcript_segments", nil}, {"card", "v3_audio_purge_pending", true}, {"card", "is_locked", true},
		{"notes", "overview", "other"}, {"notes", "title", "No speech detected"}, {"notes", "events", []any{"other"}},
		{"source", "id", nil}, {"source", "owner_uid", "someone else"}, {"source", "v3_transcript_unavailable", false},
		{"source", "record_upload_revision", int64(5)}, {"source", "v3_transcript_unavailable_revision", int64(3)},
		{"source", "record_lane_owner", "batch_sync_v1"}, {"source", "record_audio_closed", false},
		{"source", "record_sealed_at", math.Inf(1)}, {"source", "record_sealed_at", int64(0)},
		{"source", "record_upload_failed", true}, {"source", "record_audio_partial", true}, {"source", "has_content", true},
		{"source", "record_upload_sessions", []any{"upload"}}, {"source", "v3_manual_end", true},
		{"source", "claims", nil}, {"claim", "conversation_id", "other"}, {"claim", "start", time.Unix(99, 0)},
		{"source", "deleted", true}, {"source", "deleted_spans", []any{"cut"}}, {"source", "discarded", true},
		{"source", "pre_pairing_quarantine_hold", true}, {"source", "pre_pairing_quarantined", true},
		{"source", "v3_claims_transferred_to", "later"}, {"source", "is_locked", true}, {"source", "sync_merged_into", "later"},
		{"source", "sync_merged_from", []any{"other"}}, {"source", "v3_audio_erased", true},
	} {
		t.Run(tc.row+"/"+tc.key, func(t *testing.T) {
			card, m := noticeFixture()
			rec := m.docs["conversations/rec"]
			target := map[string]map[string]any{
				"card": card, "source": rec, "notes": as[map[string]any](card["structured"]),
				"claim": as[map[string]any](as[[]any](rec["claims"])[0]),
			}
			target[tc.row][tc.key] = tc.value
			if row, _, err := New(m, owner).Project(card); row != nil || !errors.Is(err, ErrHidden) {
				t.Fatalf("detail: row=%v, error=%v", row, err)
			}
			if ok, err := New(m, owner).Listed(card, &readmodel.Budget{MaxDocuments: 2}); ok || err != nil {
				t.Fatalf("list: visible=%v, error=%v", ok, err)
			}
		})
	}
}

func TestUnavailableReadBudget(t *testing.T) {
	card, m := noticeFixture()
	list := New(m, owner)
	b := &readmodel.Budget{MaxDocuments: 1}
	if ok, err := list.Listed(card, b); ok || !errors.Is(err, readmodel.ErrBudgetExhausted) || m.reads != 0 {
		t.Fatalf("over budget: %v, %v, reads %d", ok, err, m.reads)
	}
	b = &readmodel.Budget{MaxDocuments: 2}
	if ok, err := list.Listed(card, b); !ok || err != nil || m.reads != 2 || b.Charged != 2 {
		t.Fatalf("fixed notice: %v, %v, reads %d, charged %d", ok, err, m.reads, b.Charged)
	}
	for _, row := range []readmodel.Row{m.docs["conversations/rec"], {"id": "ordinary"}} {
		if ok, err := list.Listed(row, b); !ok || err != nil || m.reads != 2 || b.Charged != 2 {
			t.Fatalf("unchanged list: %v, %v, reads %d, charged %d", ok, err, m.reads, b.Charged)
		}
	}
	for _, field := range []string{"transcript_segments", "audio_files", "structured"} {
		if slices.Contains(sourceFields(true), field) {
			t.Errorf("notice source read includes %q", field)
		}
	}
	for _, fail := range []int{1, 2} {
		card, m := noticeFixture()
		m.fail, m.err = fail, errors.New("read failed")
		if ok, err := New(m, owner).Listed(card, &readmodel.Budget{MaxDocuments: 2}); ok || !errors.Is(err, ErrUnread) {
			t.Fatalf("failed read %d: visible=%v, error=%v", fail, ok, err)
		}
	}
}
