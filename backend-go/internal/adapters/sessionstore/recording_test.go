package sessionstore

import (
	"context"
	"errors"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	projection "github.com/BasedHardware/omi/backend-go/internal/recording"
	"github.com/BasedHardware/omi/backend-go/internal/recording/rules"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestRecordingConcurrentDeliveryAndCascade(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	at := time.Unix(100, 0)
	deliver := func(f projection.Fact) error {
		return q.Tenant(ctx, "owner", func(sc *queue.Scope) error { return projection.Deliver(ctx, s, sc.Admitting(), "c", f) })
	}
	var wg sync.WaitGroup
	for range 2 {
		wg.Go(func() {
			if err := deliver(projection.Fact{ID: "first", State: rules.Open, At: at}); err != nil {
				t.Error(err)
			}
		})
	}
	wg.Wait()
	exec := func(sql string) {
		t.Helper()
		if _, err := s.pool.Exec(ctx, sql); err != nil {
			t.Fatal(err)
		}
	}
	check := func(n, m int) {
		t.Helper()
		var rows, ids int
		if err := s.pool.QueryRow(ctx, "SELECT (SELECT count(*) FROM recordings),(SELECT count(*) FROM recording_facts_applied)").Scan(&rows, &ids); err != nil || rows != n || ids != m {
			t.Fatalf("rows=%d ids=%d err=%v", rows, ids, err)
		}
	}
	check(1, 1)
	for _, invalid := range []string{"state='visible',deadline_at=NULL", "state='failed',deadline_at=NULL", "state='no_audio',deadline_at=NULL,audio_bytes=1", "deadline_at=NULL", "owner_retries=3", "state='unknown'"} {
		_, err := s.pool.Exec(ctx, "UPDATE recordings SET "+invalid)
		if e, ok := errors.AsType[*pgconn.PgError](err); !ok || e.Code != "23514" {
			t.Errorf("constraint %s: %v", invalid, err)
		}
	}
	s.RecordingFailure = func() { t.Error("shadow write failed") }
	if err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		s.observePublication(ctx, sc.Admitting(), session.Session{ID: "s", ConversationID: "c", Revision: 7}, at.Add(time.Second), rules.WordsSaved)
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	check(1, 1)
	var published bool
	if err := s.pool.QueryRow(ctx, "SELECT state='words_saved' AND session_id='s' AND parts_rev=7 FROM recordings").Scan(&published); err != nil || !published {
		t.Fatalf("publication %t: %v", published, err)
	}
	exec("UPDATE recording_facts_applied SET applied_at=now()-interval '8 days'")
	if err := s.GCRecordingFacts(ctx); err != nil {
		t.Fatal(err)
	}
	check(1, 0)
	exec("DELETE FROM recordings; INSERT INTO session_privacy_purges(uid,conversation_id,finished_at) VALUES ('owner','c',now())")
	if err := deliver(projection.Fact{ID: "late", State: rules.Open, At: at}); err != nil {
		t.Fatal(err)
	}
	check(0, 0)
	exec("DELETE FROM session_privacy_purges")
	if err := deliver(projection.Fact{ID: "new", State: rules.Open, At: at}); err != nil {
		t.Fatal(err)
	}
	check(1, 1)
	exec("DELETE FROM queue_tenants WHERE uid='owner'")
	check(0, 0)
}

func TestOnlyUnboundedCloudStorage(t *testing.T) {
	user := map[string]any{"private_cloud_sync_enabled": true, "data_protection_level": "standard"}
	row := map[string]any{"private_cloud_sync_enabled": true}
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

type chunkCopier struct{ calls int }

func (c *chunkCopier) CopyHeld(_ context.Context, _ queue.Admitting, k session.IdempotencyKey, src session.ObjectRef) (session.ObjectRef, error) {
	c.calls++
	if k != "key" || src.Generation != 7 {
		return session.ObjectRef{}, queue.ErrState
	}
	return session.ObjectRef{URI: "gs://fixture/session-held/owners/hash/key/audio", Generation: 8}, nil
}

func TestHeldCopyHonorsStorageAndPurge(t *testing.T) {
	s, q := testStore(t)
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
	exe("DELETE FROM session_privacy_purges")
	pass(1)
	pass(1)
	var pinned bool
	if err := s.pool.QueryRow(ctx, "SELECT object_generation=8 AND ready_at='infinity' AND allowance_deadline IS NULL AND ("+parkDeadline+") IS NULL FROM session_chunks c").Scan(&pinned); err != nil || !pinned {
		t.Fatal("held copy not pinned", err)
	}

	// The preserved generation remains usable for speaker evidence long after staging expires.
	exe(`UPDATE sessions SET revision=1,flushed=1;
 UPDATE session_chunks SET state='complete',result='{}',received_at=now()-interval '90 days'`)
	check := func(expired, refused bool) {
		t.Helper()
		if err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
			got, err := s.Evidence(ctx, sc.Admitting(), []string{"key"})
			if err == nil && (len(got) != 1 || got[0].Expired != expired || got[0].Refused != refused) {
				t.Errorf("evidence=%+v, want expired=%v refused=%v", got, expired, refused)
			}
			return err
		}); err != nil {
			t.Fatal(err)
		}
	}
	check(false, false)
	exe("UPDATE session_chunks SET staging_purge_at=now()")
	check(true, false)
	exe("UPDATE session_chunks SET staging_purge_at=NULL; UPDATE sessions SET deleted_at=now()")
	check(false, true)
	// Clearing deleted_at cannot undo the purge queued by session_privacy_deleted.
	exe("UPDATE sessions SET deleted_at=NULL")
	check(false, true)
	exe("UPDATE session_chunks SET object_uri='gs://fixture/staged'")
	check(true, true)
}
