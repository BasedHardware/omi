package chatsessionstore

import (
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatstream"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestStreamReplyHistory(t *testing.T) {
	b := docstoretest.Open(t)
	ctx := t.Context()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: owner}})
	codec := crypt.New("test-secret-for-chat-stream-only")
	now := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
	s := New(b.Store, clock.Fixed{T: now}, func() string { return "doc-key" }, &codec)
	put(t, b, owner, "", map[string]any{"data_protection_level": "enhanced"})
	put(t, b, owner, "/chat_sessions/room", map[string]any{"plugin_id": "app", "message_ids": []string{"prior"}})
	app, err := s.StreamTarget(ctx, c, "room")
	if err != nil || app == nil || *app != "app" {
		t.Fatalf("stream target: %v %v", app, err)
	}
	r := chatstream.Reply{ID: "logical", Text: "private answer", SessionID: "room", FollowUp: "Who joined next?", AppID: app, CreatedAt: now}
	if err = s.SaveReply(ctx, c, r); err != nil {
		t.Fatal(err)
	}
	row := get(t, b, "/messages/doc-key")
	want := map[string]any{"type": "followUp", "id": "logical:followup", "text": "Who joined next?"}
	blocks, valid := row["content_blocks"].([]any)
	if !valid || len(blocks) != 1 {
		t.Fatalf("unexpected blocks %v", row["content_blocks"])
	}
	block, valid := blocks[0].(map[string]any)
	if !valid || !maps.Equal(block, want) {
		t.Fatalf("unexpected block %v", blocks[0])
	}
	if row["text"] == r.Text || row["id"] != r.ID || row["plugin_id"] != "app" || row["data_protection_level"] != "enhanced" {
		t.Fatal("invalid stored reply")
	}
	ids, ok := get(t, b, "/chat_sessions/room")["message_ids"].([]any)
	if !ok || len(ids) != 2 || ids[0] != "prior" || ids[1] != r.ID {
		t.Fatalf("links %v", ids)
	}
	rows, err := s.Messages(ctx, c, chatsessions.MessageQuery{SessionID: "room", Limit: 10})
	if err != nil || len(rows) != 1 || rows[0]["text"] != r.Text || rows[0]["id"] != r.ID {
		t.Fatalf("history %v %v", rows, err)
	}
}
