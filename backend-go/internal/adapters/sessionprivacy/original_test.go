package sessionprivacy

import (
	"context"
	"errors"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestOriginalRollbackAndPurge(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	id := strings.Repeat("a", 64)
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES ('owner','s','conv',1,2);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state) VALUES ('owner','chunk','s',1,2,'pending');
		INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys,committed)
		 VALUES ('owner',repeat('a',64),3,'accepted',ARRAY['chunk'],true),
		 ('owner',repeat('b',64),3,'in-flight',ARRAY['part'],false);
		INSERT INTO session_external_parts(uid,content_id,epoch,chunk_key,payload) VALUES ('owner',repeat('b',64),3,'part','{}');`); err != nil {
		t.Fatal(err)
	}
	var removed []string
	remove := func(key session.IdempotencyKey) error { removed = append(removed, string(key)); return nil }
	keys := []session.IdempotencyKey{"chunk", "part", "new"}
	if err := s.DiscardUncommitted(ctx, "owner", id, keys, remove); err != nil || len(removed) != 0 {
		t.Fatal("ambiguous commit lost custody", err)
	}
	if err := s.DiscardUncommitted(ctx, "owner", "other", keys, remove); err != nil || !slices.Equal(removed, []string{"new"}) {
		t.Fatal("shared staging lost", err, removed)
	}
	if err := s.EnqueueConversation(ctx, "owner", "conv"); err != nil {
		t.Fatal(err)
	}
	purge := func(_ context.Context, uid, key string) error {
		if uid != "owner" {
			return errors.New("foreign purge")
		}
		removed = append(removed, key)
		return nil
	}
	for range 2 {
		if ok, err := s.Purge(ctx, noHold(purge)); err != nil || !ok {
			t.Fatal(ok, err)
		}
	}
	if !slices.Contains(removed, string(session.OriginalKey(id, 3))) || !slices.Contains(removed, "chunk") {
		t.Fatal("purge missed original", removed)
	}
}
