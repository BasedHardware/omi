package finalizationdocs

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type markingArchive func()

func (mark markingArchive) Empty(_ context.Context, a queue.Admitting, _ finalization.Ref, _ string) (bool, error) {
	mark()
	return true, a.Err()
}

func TestRetainedQuietAfterProof(t *testing.T) {
	store, b, ref := quietFixture(t)
	row := read(t, b, conversationPath)
	delete(row, "transcript_segments")
	row["record_lane_owner"], row["server_batch_audio_closed"], row["server_batch_audio_received"] = "batch_live_v1", true, false
	row["private_cloud_sync_enabled"] = true
	put(t, b, "users/"+ref.Owner, document{"private_cloud_sync_enabled": true})
	put(t, b, conversationPath, row)
	a := queuetest.Admitting(t, ref.Owner)
	check, err := store.ArmQuiet(t.Context(), a, ref, 1, false)
	if err != nil {
		t.Fatal(err)
	}
	setRecordingLease(t, b, ref, store.Clock.Now())
	calls := 0
	store.Clock = clock.Fixed{T: check.Due}
	store.Archive = markingArchive(func() {
		calls++
		current := read(t, b, conversationPath)
		current["retained_without_transcription_at"] = nil
		put(t, b, conversationPath, current)
	})
	for _, want := range []rules.QuietAction{rules.QuietRetire, rules.QuietStale} {
		wake, err := store.WakeQuiet(t.Context(), a, check)
		if err != nil || wake.Action != want {
			t.Fatalf("wake: %+v %v", wake, err)
		}
	}
	if _, ok := read(t, b, conversationPath)["retained_without_transcription_at"]; !ok || calls != 1 || b.Exists(t, "users/"+ref.Owner+"/deleted_conversations/"+ref.ID) || read(t, b, "users/"+ref.Owner+"/recording_sessions/session")["lifecycle_phase"] != "in_progress" {
		t.Fatal("proof overrode retention")
	}
}

func TestRetainedQuietEligibility(t *testing.T) {
	for _, source := range []string{"omi", "phone"} {
		row := document{"status": "in_progress", "source": source, "record_lane_owner": "batch_live_v1", "server_batch_audio_closed": true, "server_batch_audio_received": false}
		for _, flag := range []any{nil, false, true} {
			if flag != nil {
				row["recording"] = flag
			}
			if !quietEligible(row) || !emptyBatch(row) {
				t.Fatal("changed closed eligibility")
			}
			for _, marker := range []any{nil, false, "bad"} {
				row["retained_without_transcription_at"] = marker
				if quietEligible(row) || emptyBatch(row) {
					t.Fatal("marked eligible")
				}
			}
			delete(row, "retained_without_transcription_at")
		}
		row["server_batch_audio_closed"] = false
		if emptyBatch(row) {
			t.Fatal("open eligible")
		}
		row["source"] = "other"
		if quietEligible(row) {
			t.Fatal("wrong source")
		}
	}
}
