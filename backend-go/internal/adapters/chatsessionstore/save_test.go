package chatsessionstore

import (
	"context"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestSaveConcurrentRetry(t *testing.T) {
	codec := crypt.New("test-encryption-secret-for-e2e-testing-32chars!")
	b, store, call, _ := fixture(t, &codec)
	redis := redistest.Open(t, os.Getenv)
	store.WithDeviceResults(redis)
	key := "user:" + owner + ":data_protection_level"
	t.Cleanup(func() {
		if _, err := redis.Del(context.WithoutCancel(t.Context()), key); err != nil {
			t.Error(err)
		}
	})
	put(t, b, owner, "", map[string]any{"name": "test"})
	id := "client"
	first := int64(1)
	req := chatsessions.SaveRequest{Revision: &first, ClientID: &id, Text: "one", Source: "desktop_chat", Sender: "ai"}
	type result struct {
		saved chatsessions.Saved
		err   error
	}
	replies := make(chan result, 2)
	for range 2 {
		go func() { saved, err := store.Save(t.Context(), call, req); replies <- result{saved, err} }()
	}
	created := 0
	for range 2 {
		reply := <-replies
		if reply.err != nil || reply.saved.ID != id || reply.saved.Session == nil || *reply.saved.Session != sessionID {
			t.Errorf("save: %+v %v", reply.saved, reply.err)
		}
		if reply.saved.Created {
			created++
		}
	}
	if created != 1 {
		t.Errorf("created %d times", created)
	}
	header := get(t, b, "/chat_sessions/"+sessionID)
	if header["message_count"] != int64(1) {
		t.Fatal("retry changed message count")
	}
	row := get(t, b, "/messages/"+id)
	if row["journal_revision"] != first {
		t.Fatal("initial revision missing")
	}
	for _, raw := range []any{row["text"], header[protectedPreview]} {
		plain, err := codec.Open(owner, textOr(raw, ""))
		if err != nil || string(plain) != "one" {
			t.Fatal("missing protected content")
		}
	}
	revision := int64(2)
	req.Text, req.Revision = "two", &revision
	for _, updated := range []bool{true, false} {
		saved, err := store.Save(t.Context(), call, req)
		if err != nil || saved.Updated != updated || saved.Created {
			t.Fatalf("revision: %+v %v", saved, err)
		}
	}
	if get(t, b, "")["chat_context_generation"] != int64(1) {
		t.Fatal("context invalidated more than once")
	}
}
