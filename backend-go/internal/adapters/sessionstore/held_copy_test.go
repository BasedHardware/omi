package sessionstore

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestOnlyUnboundedCloudStorage(t *testing.T) {
	t.Parallel()
	user := map[string]any{"private_cloud_sync_enabled": true, "data_protection_level": "standard"}
	row := map[string]any{"private_cloud_sync_enabled": true}
	if unboundedAudio(user, row) {
		t.Fatal("missing retention")
	}
	row["audio_retention_policy"] = "unbounded"
	if !unboundedAudio(user, row) {
		t.Fatal("explicit cloud storage refused")
	}
	for _, key := range []string{"private_cloud_sync_enabled", "storage_off", "kept_on_device", "retention_ambiguous", "retention_until", "audio_retention_days", "expires_at"} {
		for _, subject := range []map[string]any{user, row} {
			old := subject[key]
			subject[key] = key != "private_cloud_sync_enabled"
			if unboundedAudio(user, row) {
				t.Errorf("accepted %s", key)
			}
			delete(subject, key)
			if unboundedAudio(user, row) && key == "private_cloud_sync_enabled" {
				t.Error("missing storage policy accepted")
			}
			if old != nil {
				subject[key] = old
			}
		}
	}
}

type chunkCopier struct {
	calls  int
	revoke func()
}

func (c *chunkCopier) CopyHeld(_ context.Context, _ queue.Admitting, k session.IdempotencyKey, src session.ObjectRef) (session.ObjectRef, error) {
	c.calls++
	if c.revoke != nil {
		c.revoke()
	}
	if k != "key" || src.Generation != 7 {
		return session.ObjectRef{}, queue.ErrState
	}
	return session.ObjectRef{URI: "gs://fixture/session-held/owners/hash/key/audio", Generation: 8}, nil
}

func TestHeldCopyHonorsStorageAndPurge(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	b := docstoretest.Open(t)
	s.NativeDocs = b.Store
	ctx := t.Context()
	for _, name := range []string{"users/owner", "users/owner/conversations/c"} {
		if _, err := b.Raw.Doc(name).Set(ctx, map[string]any{"private_cloud_sync_enabled": true, "data_protection_level": "standard"}); err != nil {
			t.Fatal(err)
		}
	}
	exe := func(query string) {
		t.Helper()
		if _, err := s.pool.Exec(ctx, query); err != nil {
			t.Fatal(err)
		}
	}
	exe(`INSERT INTO queue_tenants(uid) VALUES('owner');
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES('owner','s','c',1,2);
 INSERT INTO session_chunks(uid,session_id,chunk_key,state,ready_at,allowance_deadline,object_uri,object_generation,capture_start_s,capture_end_s)
 VALUES('owner','s','key','pending','infinity',now()+interval '1 day','gs://fixture/staged',7,1,2);
 INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES('owner',now(),1,'test',true,false)`)
	copier := new(chunkCopier)
	pass := func(want int) {
		t.Helper()
		if err := s.PreserveHeld(ctx, &HeldCursor{}, copier); err != nil || copier.calls != want {
			t.Fatalf("calls=%d expected=%d err=%v", copier.calls, want, err)
		}
	}
	pass(0)
	exe("UPDATE session_owner_privacy SET refused=false,purge_staging=true")
	pass(0)
	exe("UPDATE session_owner_privacy SET purge_staging=false")
	pass(0) // Stale privacy generation.
	exe(`UPDATE session_chunks SET metadata='{"privacy_generation":1,"kept_on_device":true}'`)
	pass(0)
	exe(`UPDATE session_chunks SET metadata='{"privacy_generation":1}', retention_ambiguous=true`)
	pass(0)
	exe("UPDATE session_chunks SET retention_ambiguous=false; INSERT INTO session_record_retention(uid,conversation_id,blocked) VALUES('owner','c',true)")
	pass(0)
	exe("UPDATE session_record_retention SET blocked=false; INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('owner','c')")
	pass(0)
	exe("DELETE FROM session_privacy_purges; UPDATE session_chunks SET received_at=now()-interval '2 days'")
	if _, err := s.pool.Exec(ctx, parkSQL, "owner", []string{"key"}, true, int64(0), float64(0), ""); err != nil {
		t.Fatal(err)
	}
	s.RecordingFailure = func() { t.Error("held observation failed") }
	pass(0) // Missing retention policy.
	var observed bool
	if err := s.pool.QueryRow(ctx, `SELECT r.state='held' AND r.observed_at=(c.metadata->>'allowance_held_at')::timestamptz AND r.observed_at>c.received_at
 FROM recordings r JOIN session_chunks c USING(uid,session_id)`).Scan(&observed); err != nil || !observed {
		t.Fatal("wrong hold timestamp", err)
	}
	var backedOff bool
	if err := s.pool.QueryRow(ctx, `SELECT (metadata#>>'{coldline_refusal,until}')::timestamptz>now()+interval '5 hours 59 minutes' FROM session_chunks`).Scan(&backedOff); err != nil || !backedOff {
		t.Fatal("missing refusal", err)
	}
	set := func(off bool) {
		if _, err := b.Raw.Doc("users/owner/conversations/c").Set(ctx, map[string]any{"private_cloud_sync_enabled": true, "audio_retention_policy": "unbounded", "storage_off": off}); err != nil {
			t.Fatal(err)
		}
	}
	set(false)
	// A second policy transaction during the window would hit a nil client.
	s.NativeDocs = nil
	for range 100 {
		pass(0)
	}
	s.NativeDocs = b.Store
	exe("UPDATE session_chunks SET metadata=metadata-'coldline_refusal'")
	copier.revoke = func() { set(true) }
	pass(1)
	var owed bool
	if err := s.pool.QueryRow(ctx, `SELECT object_generation=7 AND metadata ? 'coldline_intent' AND metadata ? 'coldline_refusal' FROM session_chunks`).Scan(&owed); err != nil || !owed {
		t.Fatal("adopted after revocation", err)
	}
	set(false)
	copier.revoke = nil
	exe("UPDATE session_chunks SET metadata=metadata-'coldline_refusal'-'coldline_intent'")
	pass(2)
	pass(2)
	var pinned bool
	if err := s.pool.QueryRow(ctx, `SELECT object_generation=8 AND ready_at='infinity' AND allowance_deadline IS NULL AND NOT metadata ? 'coldline_intent' FROM session_chunks`).Scan(&pinned); err != nil || !pinned {
		t.Fatal("copy not pinned", err)
	}
}
