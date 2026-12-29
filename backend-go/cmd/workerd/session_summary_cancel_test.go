package main

import (
	"errors"
	"net/http"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestExternalSummaryAfterCancelledDeletion(t *testing.T) {
	t.Run("pending", func(t *testing.T) { checkCancelledSummary(t, "pending", time.Minute, false) })
	t.Run("grace", func(t *testing.T) { checkCancelledSummary(t, "pending_deletion", 5*time.Minute, true) })
	t.Run("graceUnmeasured", func(t *testing.T) { checkCancelledSummary(t, "pending_deletion", 5*time.Minute, false) })
}

func checkCancelledSummary(t *testing.T, status string, delay time.Duration, measured bool) {
	f := openRecordFixture(t, nil)
	ctx := t.Context()
	wire := recordAdmission(f.audio, sessionRecordWire{})
	wire.Chunks[0].Meta.ConversationID = ""
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatal(code)
	}
	f.settle()
	now := time.Now().Add(time.Hour)
	for range 2 {
		f.scope(func(a queue.Admitting) error {
			return f.store.Publish(ctx, a, f.sid, now, f.runtime.writer)
		})
	}
	if measured {
		f.store.SummaryRevision = "first"
	}
	targets, err := f.store.SummaryTargets(ctx, now, 10)
	if err != nil || len(targets) != 1 || targets[0].ID != f.sid {
		t.Fatalf("initial summary targets: %v %v", targets, err)
	}
	const handler = "https://example.org/v2/enrichment/run"
	calls := 0
	out := batchfollow.SessionOutbox{
		Docs:  f.db.Store,
		Admit: func(string) bool { return true },
		Submit: func(row session.Session, _ string, version int64) error {
			calls++
			if row.ID != f.sid || version != 1 {
				t.Fatalf("unexpected dispatch: %q version %d", row.ID, version)
			}
			return nil
		},
	}
	out.Policy.Default = batchfollow.Dispatch{Queue: "queue", Handler: handler, Audience: handler, InvokerSA: "tasks@example.org"}
	summarize := func(at time.Time) error {
		var result error
		f.scope(func(a queue.Admitting) error {
			result = f.store.Summarize(ctx, a, targets[0], at, out)
			return nil
		})
		return result
	}
	f.db.Mark(t, f.uid, map[string]any{"wipe_status": status})
	err = summarize(now)
	if !errors.Is(err, docstore.ErrOwnerDeleting) || calls != 0 ||
		f.count("SELECT count(*) FROM sessions WHERE deleted_at IS NULL AND summary_at IS NULL AND summary_retry_at IS NOT NULL") != 1 ||
		f.count("SELECT count(*) FROM session_privacy_purges") != 0 {
		t.Errorf("expected deferred summary, got %v, calls=%d", err, calls)
	}
	f.db.Mark(t, f.uid, map[string]any{"wipe_status": "cancelled"})
	if err := summarize(now.Add(delay - time.Second)); err != nil || calls != 0 {
		t.Fatalf("early dispatch: %v, calls=%d", err, calls)
	}
	for range 2 {
		if err := summarize(now.Add(delay)); err != nil {
			t.Fatal(err)
		}
	}
	if calls != 1 || f.count("SELECT count(*) FROM sessions WHERE summary_at IS NOT NULL AND summary_retry_at IS NULL") != 1 {
		t.Errorf("expected one summary after cancellation, got %d", calls)
	}
	wire.Chunks[0].Capture += 7
	if code := f.post(f.uid, wire); code != http.StatusOK || f.count("SELECT count(*) FROM session_chunks") != 2 {
		t.Fatalf("adjacent upload after cancellation: %d", code)
	}
}
