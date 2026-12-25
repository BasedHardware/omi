package batchconv

import (
	"maps"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Notes that stayed empty get two more budgets, each with words the conversation gains.
func TestLateWordsRearmEmptyNotesTwice(t *testing.T) {
	ctx := t.Context()
	db := docstoretest.Open(t)
	user := db.Raw.Collection("users").Doc(testSessionOwner)
	if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
		t.Fatal(err)
	}
	writer := testSessionWriter(t, db, map[string]int{})
	a := queuetest.Admitting(t, testSessionOwner)
	row := session.Session{UID: testSessionOwner, ID: "session", CaptureStart: 100, CaptureEnd: 101, Revision: 1}
	target, err := writer.Initialize(ctx, a, row)
	if err != nil {
		t.Fatal(err)
	}
	row.ConversationID, row.Protection = target.ID, target.Protection
	ref := user.Collection("conversations").Doc(target.ID)
	chunks := []session.Chunk{sessionResult(row, 100, "speech")}
	read := func() map[string]any {
		t.Helper()
		snap, readErr := ref.Get(ctx)
		if readErr != nil {
			t.Fatal(readErr)
		}
		return snap.Data()
	}
	flush := func(change map[string]any) map[string]any {
		t.Helper()
		fields := read()
		maps.Copy(fields, change)
		if _, setErr := ref.Set(ctx, fields); setErr != nil {
			t.Fatal(setErr)
		}
		row.Revision++
		if flushErr := writer.Flush(ctx, a, row, chunks); flushErr != nil {
			t.Fatal(flushErr)
		}
		return read()
	}
	if err = writer.Flush(ctx, a, row, chunks); err != nil {
		t.Fatal(err)
	}
	blocked := map[string]any{"summary_blocked_reason": "empty_output_exhausted", "summary_empty_failures": 3, "summary_due_at": nil}
	// A summary that waits for the owner to open the conversation is not Go's to rearm.
	blocked["processing_tier"] = "historical"
	if got := flush(blocked); got["summary_blocked_reason"] != "empty_output_exhausted" || got["summary_empty_rearms"] != nil {
		t.Fatal("historical row was rearmed")
	}
	blocked["processing_tier"] = nil
	for want := int64(1); want <= 2; want++ {
		got := flush(blocked)
		if got["summary_blocked_reason"] != nil || got["summary_empty_failures"] != int64(0) || got["summary_empty_rearms"] != want || got["summary_due_at"] != nil {
			t.Fatalf("rearm %d: %v %v %v due %v", want, got["summary_blocked_reason"], got["summary_empty_failures"], got["summary_empty_rearms"], got["summary_due_at"])
		}
		// The same revision again is a replay.
		maps.Copy(got, blocked)
		if _, err = ref.Set(ctx, got); err != nil {
			t.Fatal(err)
		}
		if err = writer.Flush(ctx, a, row, chunks); err != nil {
			t.Fatal(err)
		}
		if replay := read(); replay["summary_empty_rearms"] != want || replay["summary_blocked_reason"] != "empty_output_exhausted" {
			t.Fatal("replay granted a budget")
		}
	}
	if got := flush(blocked); got["summary_blocked_reason"] != "empty_output_lifetime_exhausted" || got["summary_empty_rearms"] != int64(2) {
		t.Fatalf("third budget: %v", got["summary_blocked_reason"])
	}
	if got := flush(nil); got["summary_blocked_reason"] != "empty_output_lifetime_exhausted" {
		t.Fatal("lifetime stop reopened")
	}
}
