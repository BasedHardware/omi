package main

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/llmgateway"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// The consumer contract: the Go client the workers already use (internal/adapters/llmgateway,
// written against the Python gateway) is pointed at this gateway over loopback, unchanged.

func TestTheExistingGoClientCompletesReplaysAndRecoversAgainstThisGateway(t *testing.T) {
	t.Parallel()
	g := start(t, lanes())
	client, err := llmgateway.New(llmgateway.Config{BaseURL: g.url, ServiceToken: testToken, Timeout: 30 * time.Second}, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(client.Close)
	guard := queuetest.Guarded(t, testUID, "job-test-1")
	request := llmgateway.Request{
		Step: "notes", JobCreatedAt: clock.System{}.Now(), Feature: llmgateway.ConversationStructure,
		Messages: []llmgateway.Message{{Role: "user", Text: "synthetic prompt"}},
	}
	first, err := client.Complete(t.Context(), guard, request)
	if err != nil || first != "synthetic answer" {
		t.Fatalf("Complete = %q, %v", first, err)
	}
	again, err := client.Complete(t.Context(), guard, request)
	if err != nil || again != first {
		t.Fatalf("a second Complete for the same step = %q, %v", again, err)
	}
	recovered, err := client.Recover(t.Context(), guard, request.Step)
	if err != nil || recovered != first {
		t.Fatalf("Recover = %q, %v", recovered, err)
	}
	if calls := len(g.provider.Calls()); calls != 1 {
		t.Fatalf("one job step paid for %d provider calls, want 1", calls)
	}
	if n := g.ledgerSize(); n != 1 {
		t.Fatalf("one job step wrote %d ledger records, want 1", n)
	}
	other := queuetest.Guarded(t, "uid-test-2", "job-test-1")
	if _, recoverErr := client.Recover(t.Context(), other, request.Step); recoverErr == nil {
		t.Fatal("another tenant recovered this tenant's completion")
	}
}
