package sessionprivacy

import (
	"context"
	"errors"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestPurgeKeepsRowsUntilObjectsAreGoneAndFencesReplay(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('owner'),('other');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s)
			VALUES ('owner','s','conv',1,2),('owner','s2','keep',100,101),('other','s','conv',1,2);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state)
			VALUES ('owner','chunk','s',1,2,'pending'),('owner','keep','s2',100,101,'pending'),
			       ('other','chunk','s',1,2,'pending');
	`); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		if err := s.EnqueueConversation(ctx, "owner", "conv"); err != nil {
			t.Fatal(err)
		}
	}
	if err := s.Admit(ctx, "owner", []Capture{{Start: 1, End: 2}}, 0, func() error {
		t.Fatal("targetless capture admitted before the deletion range was known")
		return nil
	}); !errors.Is(err, queue.ErrErased) {
		t.Fatalf("admission before purge = %v", err)
	}
	verify := func(context.Context, string, string) (bool, error) {
		t.Fatal("trusted post-commit deletion must not need rediscovery")
		return false, nil
	}
	var removed []string
	storageDown := errors.New("synthetic storage failure")
	remove := func(_ context.Context, uid, key string) error {
		removed = append(removed, uid+"/"+key)
		if len(removed) == 1 {
			return storageDown
		}
		return nil
	}
	if worked, err := s.Purge(ctx, remove, verify); !worked || err != nil {
		t.Fatalf("fence: %t %v", worked, err)
	}
	if err := s.Admit(ctx, "owner", []Capture{{Start: 100, End: 101}}, 0, func() error { return nil }); err != nil {
		t.Fatalf("admission outside the fenced range = %v", err)
	}
	if worked, err := s.Purge(ctx, remove, verify); !worked || !errors.Is(err, storageDown) {
		t.Fatalf("failed deletion: %t %v", worked, err)
	}
	assertPurgeRows(t, s, 3)
	if _, err := s.pool.Exec(ctx, "UPDATE session_privacy_purges SET retry_at=clock_timestamp()"); err != nil {
		t.Fatal(err)
	}
	if worked, err := s.Purge(ctx, remove, verify); !worked || err != nil {
		t.Fatalf("retried deletion: %t %v", worked, err)
	}
	assertPurgeRows(t, s, 2)
	if !slices.Equal(removed, []string{"owner/chunk", "owner/chunk"}) {
		t.Fatalf("object prefixes: %v", removed)
	}
	if err := s.Admit(ctx, "owner", []Capture{{Start: 1, End: 2}}, 0, func() error {
		t.Fatal("deleted capture restaged")
		return nil
	}); !errors.Is(err, queue.ErrErased) {
		t.Fatalf("admission = %v", err)
	}
	if err := s.EnqueueConversation(ctx, "owner", "conv"); err != nil {
		t.Fatal(err)
	}
	if age, err := s.OldestPendingAge(ctx); age != 0 || err != nil {
		t.Fatalf("pending purge age = %v, %v", age, err)
	}
}

func TestDeletingNoticeQueuesOwnerWithoutSessionRows(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	n := Notice{UID: "owner", Revision: time.Unix(1234, 0), Deleting: true, Refused: true}
	for range 2 {
		if err := s.Apply(ctx, n); err != nil {
			t.Fatal(err)
		}
	}
	var removed []string
	remove := func(_ context.Context, uid, key string) error {
		removed = append(removed, uid+"/"+key)
		return nil
	}
	for range 2 {
		if worked, err := s.Purge(ctx, remove, nil); !worked || err != nil {
			t.Fatalf("account purge: %t %v", worked, err)
		}
	}
	if worked, err := s.Purge(ctx, remove, nil); worked || err != nil || !slices.Equal(removed, []string{"owner/"}) {
		t.Fatalf("purge repeated: %t %v %v", worked, err, removed)
	}
}

func assertPurgeRows(t *testing.T, s Store, want int) {
	t.Helper()
	var sessions, chunks int
	err := s.pool.QueryRow(t.Context(), "SELECT (SELECT count(*) FROM sessions),(SELECT count(*) FROM session_chunks)").Scan(&sessions, &chunks)
	if err != nil || sessions != want || chunks != want {
		t.Fatalf("rows = sessions %d, chunks %d, error %v", sessions, chunks, err)
	}
}

func TestPurgePreservesOnlyFlushedBackfillUsage(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	_, setupErr := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) VALUES ('owner');
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,dirty_since)
 VALUES ('owner','s','conv',0,10,2,1,now());
 INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,metadata,speech_seconds,result,upload_ids,backfill_revision)
 SELECT 'owner',lane||rev,'s',0,10,'complete',jsonb_build_object(lane||'_content',repeat(left(lane,1),64)),3.25,'{}',ARRAY['handle'],rev
 FROM unnest(ARRAY['journal','hold']) lane CROSS JOIN generate_series(0,2) rev;
 INSERT INTO session_external_receipts(uid,content_id,epoch,handle,committed,keys)
 SELECT 'owner',repeat(left(lane,1),64),1,'handle',true,ARRAY[lane||0,lane||1,lane||2]
 FROM unnest(ARRAY['journal','hold']) lane;`)
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	if err := s.EnqueueConversation(ctx, "owner", "conv"); err != nil {
		t.Fatal(err)
	}
	remove := func(context.Context, string, string) error { return nil }
	for range 2 {
		if worked, err := s.Purge(ctx, remove, nil); !worked || err != nil {
			t.Fatalf("purge %t %v", worked, err)
		}
	}
	var count int
	err := s.pool.QueryRow(ctx, `SELECT count(*) FROM session_external_receipts WHERE cancelled AND purged_count=3 AND purged_unprojected
 AND purged_journal_seconds=CASE WHEN left(content_id,1)='j' THEN 3.25 ELSE 0 END
 AND purged_hold_seconds=CASE WHEN left(content_id,1)='h' THEN 3.25 ELSE 0 END`).Scan(&count)
	if err != nil || count != 2 {
		t.Fatalf("receipts %d %v", count, err)
	}
}

// Deleting a conversation keeps the seconds it used and returns the rest: a
// transcribed clip keeps its speech, one never transcribed keeps nothing, and one
// whose books are already settled changes nothing. An odd row is deleted too.
func TestPurgeReturnsReservedSecondsTheConversationDidNotUse(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) VALUES ('owner');
 INSERT INTO owner_usage(uid) VALUES ('owner');
 INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds) VALUES
 ('owner','monthly:2026-12','2026-12','processing',7510),('owner','speech:2026-12','2026-12','none',410);
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES ('owner','s','conv',0,20000);
 INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,speech_seconds,metadata) VALUES
 ('owner','spoken','s',0,3600,'complete',360,'{"free_period":"2026-12","free_reserved":3600}'),
 ('owner','waiting','s',4000,7600,'pending',0,'{"free_period":"2026-12","free_reserved":3600}'),
 ('owner','settled','s',8000,8100,'complete',50,'{"free_period":"2026-12","free_reserved":100,"free_settled":true}'),
 ('owner','odd','s',9000,9100,'pending',0,'{"free_period":"2026-12","free_reserved":"x"}'),
 ('owner','plain','s',9200,9300,'pending',0,NULL);`); err != nil {
		t.Fatal(err)
	}
	if err := s.EnqueueConversation(ctx, "owner", "conv"); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		if worked, err := s.Purge(ctx, func(context.Context, string, string) error { return nil }, nil); !worked || err != nil {
			t.Fatalf("purge %t %v", worked, err)
		}
	}
	assertPurgeRows(t, s, 0)
	var reserved, speech float64
	if err := s.pool.QueryRow(ctx, `SELECT max(seconds) FILTER (WHERE request_key='monthly:2026-12'),
 max(seconds) FILTER (WHERE request_key='speech:2026-12') FROM session_audio_reservations`).Scan(&reserved, &speech); err != nil {
		t.Fatal(err)
	}
	if reserved != 7510-3240-3600 || speech != 410 {
		t.Fatalf("reserved %v, speech %v; want 670 and 410", reserved, speech)
	}
}

func TestOldestPendingAges(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if ages, err := s.OldestPendingAges(ctx); err != nil || ages != (PendingAges{}) {
		t.Fatalf("empty: %+v %v", ages, err)
	}
	if _, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) VALUES ('owner');
 INSERT INTO session_privacy_purges(uid,conversation_id,enqueued_at,finished_at) VALUES
 ('owner','',now()-interval '1 hour',NULL),
 ('owner','conv',now()-interval '2 hours',NULL),
 ('owner','done',now()-interval '1 day',now());
 INSERT INTO session_chunks(uid,chunk_key,capture_start_s,capture_end_s,state,settled_at,staging_purge_at)
 VALUES ('owner','chunk',1,2,'silent',now()-interval '3 hours',now()+interval '30 seconds');`); err != nil {
		t.Fatal(err)
	}
	a, err := s.OldestPendingAges(ctx)
	if err != nil || a.Account.Truncate(time.Hour) != time.Hour || a.Conversation.Truncate(time.Hour) != 2*time.Hour || a.Staging.Truncate(time.Hour) != 3*time.Hour || a.Oldest() != a.Staging {
		t.Fatalf("ages: %+v %v", a, err)
	}
}
