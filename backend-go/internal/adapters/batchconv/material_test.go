package batchconv

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
)

func TestWorkerSpeechBuildsAssignmentWrites(t *testing.T) {
	t.Parallel()
	speech := 2.0
	now := time.Unix(1800000000, 0).UTC()
	snapshot := batch.ProjectionSnapshot{
		Unit: batch.Unit{Key: batch.UnitKey{OwnerID: "fixture", SegmentID: "segment"},
			Position: rules.Position{CaptureAt: float64(now.Unix())}, DurationSeconds: 3, RequiresAdmission: true},
		Authority: batch.Authority{Owner: batch.Owner{ID: "fixture", Epoch: 1}},
		Upload:    batch.Upload{Binding: rules.ProjectionBinding{Source: "omi", DataProtectionLevel: "standard"}},
		Input:     rules.ProjectionInput{Now: now, Entry: rules.LogEntry{Result: batch.ResultReceipt{SpeechSeconds: &speech}}},
	}
	media, err := decodeSpeech([]byte(`{"audio_seconds":3,"speech_seconds":2,"words":[{"word":"fixture","timestamp":[0.5,1]}],"speech_spans":[{"start":0,"end":2}]}`), snapshot)
	if err != nil {
		t.Fatal(err)
	}
	parts, err := rules.SplitAssignmentMedia(media, 300, urlUUID)
	if err != nil || len(parts) != 1 {
		t.Fatalf("split: %v", err)
	}
	part, err := makePart(snapshot, batch.ProjectionPolicy{}, parts[0], 0, 1)
	if err != nil {
		t.Fatal(err)
	}
	in := batch.AssignmentInput{Snapshot: snapshot, Part: part}
	for range 6 {
		plan, err := PlanAssignment(in)
		if err != nil {
			t.Fatal(err)
		}
		if len(plan.PointReads) != 0 {
			for _, row := range plan.PointReads {
				in.ReadSet.Documents = append(in.ReadSet.Documents, batch.ConversationDocument{Row: row})
			}
			continue
		}
		for _, mutation := range plan.Group.Mutations {
			if mutation.Row.Collection == "conversations" && len(mutation.Fields["transcript_segments"]) > 2 &&
				plan.Group.Receipt.IncomingSegments == 1 && plan.Group.Receipt.SpeechSeconds == 2 {
				return
			}
		}
		t.Fatal("no receipted transcript write")
	}
	t.Fatal("assignment failed to converge")
}
