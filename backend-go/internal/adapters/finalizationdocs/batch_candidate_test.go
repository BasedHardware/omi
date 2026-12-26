package finalizationdocs

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
)

func TestBatchPreflight(t *testing.T) {
	now := time.Unix(200000, 0).UTC()
	w := finalization.BatchWake{Session: "s", Token: "original", Version: 2}
	b := batchSnapshot{row: document{"version": int64(2), "task_token": "repair", "go_session_summary": w.Session, "go_batch_notes_key": "op", "go_batch_version": int64(2), "due_at": now.Add(time.Minute).Unix(), "first_pending_at": now.Unix()}}
	if err := b.preflight(w, now, false); err != nil {
		t.Fatal("rollback lost paid recovery", err)
	}
	b.row["go_batch_version"] = int64(1)
	if !errors.Is(b.preflight(w, now, false), finalization.ErrStale) {
		t.Fatal("stale token reused on rollback")
	}
	b.row["task_token"] = w.Token
	if _, ok := errors.AsType[*SessionHandbackError](b.preflight(w, now, false)); !ok {
		t.Fatal("new obligation held by old reservation")
	}
	delete(b.row, "go_batch_notes_key")
	if early, ok := errors.AsType[*finalization.BatchNotDueError](b.preflight(w, now, true)); !ok || early.Delay != time.Minute {
		t.Fatal("early wake did not yield")
	}
	b.row["first_pending_at"] = now.Add(-72 * time.Hour).Unix()
	if err := b.preflight(w, now, true); err != nil {
		t.Fatal("historical wake must run normal custody checks", err)
	}
}
