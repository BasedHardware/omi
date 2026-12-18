package sessionprivacy

import (
	"crypto/sha256"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestPublicationRechecksExplicitPurgeTarget(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,target_conversation_id,capture_start_s,capture_end_s)
		VALUES ('owner','local','target',1,2),('owner','keep','other',3,4)`); err != nil {
		t.Fatal(err)
	}
	if err := s.EnqueueConversation(ctx, "owner", "target"); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		for id, want := range map[string]bool{"local": true, "keep": false} {
			got, err := s.PublicationRefused(ctx, "owner", id)
			if err != nil || got != want {
				t.Fatalf("refused(%s) = %t, %v, want %t", id, got, err, want)
			}
		}
	}
}

func TestMalformedProjectionCannotReleaseDeletion(t *testing.T) {
	s := openTestStore(t)
	docs := docstoretest.Open(t)
	ctx := t.Context()
	now := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	if err := s.Apply(ctx, Notice{UID: "owner", Revision: now, Refused: true, Deleting: true}); err != nil {
		t.Fatal(err)
	}
	key := fmt.Sprintf("%x", sha256.Sum256([]byte("owner")))
	_, err := docs.Raw.Collection(privacyCollection).Doc(key).Set(ctx, map[string]any{
		"go_owner_key": key, "go_revision": now.Add(time.Second), "go_deleting": "true",
	})
	if err != nil {
		t.Fatal(err)
	}
	if err = s.refreshOwner(ctx, docs.Store, "owner"); err == nil {
		t.Error("accepted a non-boolean deletion flag")
	}
	var pending bool
	err = s.pool.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_privacy_purges
		WHERE uid='owner' AND conversation_id='' AND finished_at IS NULL)`).Scan(&pending)
	if err != nil || !pending {
		t.Fatalf("lost deletion duty: pending=%t, err=%v", pending, err)
	}
}
