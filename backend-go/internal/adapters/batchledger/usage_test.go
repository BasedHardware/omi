package batchledger

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestCompletionBillsHourlyAndMonthlyOnce(t *testing.T) {
	t.Parallel()
	f := setup(t)
	f.ledger.config.CompletionBilling = HourlyBilling{}
	f.put(t, "users/"+ownerID, map[string]any{"subscription": map[string]any{"plan": "pro"}})
	auth := f.bind(t).Authority
	now := time.Date(2026, 12, 4, 4, 0, 0, 0, time.UTC)
	ctx := t.Context()
	g := queue.GuardedForTest(t, ownerID, "complete")
	r, err := f.ledger.PrepareCompletion(ctx, g, batch.CompletionWrite{
		Snapshot: batch.CompletionSnapshot{Authority: auth, SeenSequence: 1, StatusVersion: 1},
		Decision: rules.SettlementDecision{Result: &rules.ContentResult{}, SpeechSeconds: 3.75},
		Usage:    rules.SettleUsage(rules.UsageInput{ContentID: auth.ContentID, SpeechSeconds: 3.75, Now: now}),
		Status:   batch.PhoneStatus{Poll: rules.PhonePoll{Access: rules.PollAllowed, JobID: auth.UploadID, Status: rules.PhoneCompleted}},
	})
	if err != nil {
		t.Fatal(err)
	}
	for range 2 {
		if err := f.ledger.CommitCompletion(ctx, g, r); err != nil {
			t.Fatal(err)
		}
	}
	_, hour := f.row(t, "users/"+ownerID+"/hourly_usage/2026-12-04-04")
	_, month := f.row(t, "users/"+ownerID+"/monthly_usage_totals/2026-12")
	_, row := f.row(t, contentPath)
	totals, _ := month["totals"].(map[string]any)
	if hour["speech_seconds"] != int64(3) || totals["transcription_seconds"] != int64(3) ||
		row["usage_committed_seconds"] != 3.75 || row["status"] != "completed" {
		t.Fatal("usage or completion did not settle once")
	}
}
