package batchfollow

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestLateRecordingUsesQuietPythonRebuild(t *testing.T) {
	for _, recording := range []bool{true, false} {
		b := newLateBench(t)
		b.row.Kind = session.NativeRecord
		b.row.RetentionGeneration = 1
		b.merge(b.card, document{"recording": recording, "record_lane_owner": session.RecordLaneOwner, "summary_output_present": true, "user_action_items_revision": 1, "v3_speech_landed_at": b.now})
		b.words()
		b.enqueue(session.SummaryAccepted)
		row := b.get(b.outbox)
		late := field[document](row, "go_late")
		if late["quiet"] != true || late["tasks"] != "keep" || late["extra"] != true || late["version"] != row["version"] || row["go_retention_generation"] != int64(1) {
			t.Fatalf("late recording request: %v", late)
		}
		b.finish(nil)
		b.enqueue(session.SummaryAlreadyAccepted)
		if len(b.wakes) != 2 {
			t.Fatal("replay sent another wake")
		}
	}
}

func TestLateRecordingLeavesClosedRowsAlone(t *testing.T) {
	for _, key := range []string{"is_locked", "discarded", "deleted"} {
		t.Run(key, func(t *testing.T) {
			b := newLateBench(t)
			b.row.Kind = session.NativeRecord
			b.merge(b.card, document{"record_lane_owner": session.RecordLaneOwner, key: true})
			b.words()
			if key == "deleted" {
				if _, err := b.out.EnqueueSession(t.Context(), b.a, b.row, b.now); !errors.Is(err, session.ErrDeleted) {
					t.Fatal(err)
				}
			} else {
				b.enqueue(session.SummaryParked)
			}
			if len(b.wakes) != 1 || b.get(b.outbox)["dormant"] != true {
				t.Fatal("closed recording woke notes")
			}
		})
	}
}
