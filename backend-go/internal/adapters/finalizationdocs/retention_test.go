package finalizationdocs

import (
	"context"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type markingArchive func()

func (mark markingArchive) Empty(_ context.Context, a queue.Admitting, _ finalization.Ref, _ string) (bool, error) {
	mark()
	return true, a.Err()
}

func TestRetainedQuietAfterProof(t *testing.T) {
	testRetainedQuietBudget(t, true)
}

func TestRetainedQuietAtWake(t *testing.T) {
	testRetainedQuietBudget(t, false)
}

func testRetainedQuietBudget(t *testing.T, afterProof bool) {
	t.Helper()
	reads, writes := 0, 0
	b := docstoretest.OpenAccounted(t, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, count int) { reads += count },
		Write:   func(_, _, _ string) { writes++ },
	})
	store := Store{Docs: b.Store, Clock: clock.Fixed{T: time.Unix(2000, 0)}}
	ref := finalization.Ref{Owner: "fixture-owner", ID: "fixture-conversation"}
	row := document{"status": "in_progress", "source": "omi", "last_speech_at": store.Clock.Now(),
		"external_data": document{"recording_session_id": "session"}}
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
	mark := func() {
		current := read(t, b, conversationPath)
		current["retained_without_transcription_at"] = nil
		put(t, b, conversationPath, current)
	}
	store.Archive = markingArchive(func() { calls++; mark() })
	wantReads, wantWrites, wantCalls := 4, 1, 0
	if afterProof {
		wantReads, wantCalls = 11, 1
	} else {
		mark()
	}
	for _, want := range []rules.QuietAction{rules.QuietRetire, rules.QuietStale} {
		reads, writes = 0, 0
		wake, err := store.WakeQuiet(t.Context(), a, check)
		t.Logf("wake %v reads=%d writes=%d", want, reads, writes)
		if reads != wantReads || writes != wantWrites {
			t.Fatalf("expected %d reads and %d writes", wantReads, wantWrites)
		}
		wantReads, wantWrites = 2, 0
		if err != nil || wake.Action != want {
			t.Fatalf("wake: %+v %v", wake, err)
		}
	}
	if _, ok := read(t, b, conversationPath)["retained_without_transcription_at"]; !ok || calls != wantCalls || b.Exists(t, "users/"+ref.Owner+"/deleted_conversations/"+ref.ID) || read(t, b, "users/"+ref.Owner+"/recording_sessions/session")["lifecycle_phase"] != "in_progress" {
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
