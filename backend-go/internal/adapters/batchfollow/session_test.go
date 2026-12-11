package batchfollow

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSessionSummaryEnqueuesOnce(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	owner := "summary-owner"
	row := session.Session{ID: "one-session", UID: owner, ConversationID: "conversation"}
	if _, err := db.Raw.Collection("users").Doc(owner).Collection("conversations").Doc(row.ConversationID).Set(ctx, map[string]any{"language": "en"}); err != nil {
		t.Fatal(err)
	}
	outbox := SessionOutbox{Docs: db.Store}
	a := queue.AdmittingForTest(t, owner)
	now := time.Unix(900, 0).UTC()
	for i := range 2 {
		if err := outbox.EnqueueSession(ctx, a, row, now.Add(time.Duration(i)*time.Minute)); err != nil {
			t.Fatal(err)
		}
	}
	got, err := db.Raw.Collection(outboxCollection).Doc(digest(owner + "\x00" + row.ConversationID)).Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	data := got.Data()
	if data["go_session_summary"] != row.ID || data["language"] != "en" || number(data["due_at"]) != 900 || number(data["version"]) != 1 {
		t.Fatalf("outbox entry: %v", data)
	}
}

func TestReopenedSummaryClearsExpiry(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	row := session.Session{ID: "next", UID: "owner", ConversationID: "conversation"}
	now := time.Unix(900, 0).UTC()
	if _, err := db.Raw.Collection("users").Doc(row.UID).Collection("conversations").Doc(row.ConversationID).Set(ctx, document{"language": "en"}); err != nil {
		t.Fatal(err)
	}
	ref := db.Raw.Collection(outboxCollection).Doc(digest(row.UID + "\x00" + row.ConversationID))
	if _, err := ref.Set(ctx, document{"dormant": true, "expires_at": now.Add(time.Minute), "go_session_summary": "previous"}); err != nil {
		t.Fatal(err)
	}
	outbox := SessionOutbox{Docs: db.Store}
	if err := outbox.EnqueueSession(ctx, queue.AdmittingForTest(t, row.UID), row, now); err != nil {
		t.Fatal(err)
	}
	snap, err := ref.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	data := snap.Data()
	if data["go_session_summary"] != row.ID || data["dormant"] != false || data["expires_at"] != nil {
		t.Fatalf("reopened summary still dormant or expiring: %v", data)
	}
}
