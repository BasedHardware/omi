package batchfollow

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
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
	a := queuetest.Admitting(t, owner)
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
