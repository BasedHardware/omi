package batchledger

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestPhoneStatusIsMonotonicAndRevocationRedactsResult(t *testing.T) {
	t.Parallel()
	f := setup(t)
	bound := f.bind(t)
	_, row := f.row(t, contentPath)
	if row["batch_go"].(map[string]any)["status"].(map[string]any)["status"] != "queued" {
		t.Fatal("admission did not seed queued status")
	}
	ctx := t.Context()
	g := queue.GuardedForTest(t, ownerID, "project")
	write := batch.PhoneStatusWrite{Authority: bound.Authority, Version: 3, Status: batch.PhoneStatus{Poll: rules.PhonePoll{
		JobID: bound.Authority.UploadID, Access: rules.PollAllowed, Status: rules.PhoneCompleted,
		Result: &rules.ContentResult{NewMemories: []string{"target"}},
	}}}
	if err := f.ledger.PublishPhoneStatus(ctx, g, write); err != nil {
		t.Fatal(err)
	}
	write.Version, write.Status.Poll.Status = 2, rules.PhoneProcessing
	if err := f.ledger.PublishPhoneStatus(ctx, g, write); err != nil {
		t.Fatal(err)
	}
	_, row = f.row(t, contentPath)
	if row["batch_go"].(map[string]any)["status"].(map[string]any)["status"] != "completed" {
		t.Fatal("older status overwrote completion")
	}
	f.put(t, privacyPath, privacyFields(8, "blocked", "1123456789abcdef0123456789abcdef"))
	if err := f.ledger.PublishPhoneStatus(ctx, g, write); err != nil {
		t.Fatal(err)
	}
	_, row = f.row(t, contentPath)
	view := row["batch_go"].(map[string]any)["status"].(map[string]any)
	if view["privacy_blocked"] != true || view["result"] != nil {
		t.Fatal("revocation left a readable result")
	}
}
