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
	var removed []string
	storageDown := errors.New("synthetic storage failure")
	remove := func(_ context.Context, uid, key string) error {
		removed = append(removed, uid+"/"+key)
		if len(removed) == 1 {
			return storageDown
		}
		return nil
	}
	erase := noHold(remove)
	erase.Verify = func(context.Context, string, string) (Verdict, error) {
		t.Fatal("trusted post-commit deletion must not need rediscovery")
		return VerdictUnknown, nil
	}
	if worked, err := s.Purge(ctx, erase); !worked || err != nil {
		t.Fatalf("fence: %t %v", worked, err)
	}
	if err := s.Admit(ctx, "owner", []Capture{{Start: 100, End: 101}}, 0, func() error { return nil }); err != nil {
		t.Fatalf("admission outside the fenced range = %v", err)
	}
	if worked, err := s.Purge(ctx, erase); !worked || !errors.Is(err, storageDown) {
		t.Fatalf("failed deletion: %t %v", worked, err)
	}
	assertPurgeRows(t, s, 3)
	if _, err := s.pool.Exec(ctx, "UPDATE session_privacy_purges SET retry_at=clock_timestamp()"); err != nil {
		t.Fatal(err)
	}
	if worked, err := s.Purge(ctx, erase); !worked || err != nil {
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
		if worked, err := s.Purge(ctx, noHold(remove)); !worked || err != nil {
			t.Fatalf("account purge: %t %v", worked, err)
		}
	}
	if worked, err := s.Purge(ctx, noHold(remove)); worked || err != nil || !slices.Equal(removed, []string{"owner/"}) {
		t.Fatalf("purge repeated: %t %v %v", worked, err, removed)
	}
}

// Python sends a notice for every conversation an owner deletes. Only one with audio here may take the
// account's erase gate, and audio held for a live recording names it only as the target.
func TestPurgeTakesTheEraseGateOnlyForAudioItHas(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,target_conversation_id,capture_start_s,capture_end_s) VALUES ('owner','s','live',1,2);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,ready_at)
			VALUES ('owner','held','s',1,2,'pending','infinity')`); err != nil {
		t.Fatal(err)
	}
	gates, removed := 0, []string{}
	erase := noHold(func(_ context.Context, _, key string) error { removed = append(removed, key); return nil })
	begin := erase.Begin
	erase.Begin = func(ctx context.Context, uid string) (bool, func(context.Context) error, error) {
		gates++
		return begin(ctx, uid)
	}
	purge := func(uid, conversation string) {
		t.Helper()
		if err := s.EnqueueConversation(ctx, uid, conversation); err != nil {
			t.Fatal(err)
		}
		for {
			worked, err := s.Purge(ctx, erase)
			if err != nil {
				t.Fatal(err)
			}
			if !worked {
				break
			}
		}
		if age, err := s.OldestPendingAge(ctx); age != 0 || err != nil {
			t.Fatalf("%s is still owed: %v %v", conversation, age, err)
		}
	}
	purge("owner", "unknown")
	purge("stranger", "unknown")
	if gates != 0 || len(removed) != 0 {
		t.Fatalf("nothing to erase took %d gates and removed %v", gates, removed)
	}
	assertPurgeRows(t, s, 1)
	purge("owner", "live")
	if gates != 1 || !slices.Equal(removed, []string{"held"}) {
		t.Fatalf("held audio of a live recording: %d gates, removed %v", gates, removed)
	}
	assertPurgeRows(t, s, 0)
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
		if worked, err := s.Purge(ctx, noHold(remove)); !worked || err != nil {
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
 ('owner','monthly:2026-12','2026-12','processing',7510),('owner','speech:2026-12','2026-12','none',50);
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES ('owner','s','conv',0,20000);
 INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,speech_seconds,metadata) VALUES
 ('owner','spoken','s',0,3600,'complete',360,'{"free_period":"2026-12","free_reserved":3600,"speech_due":true,"fresh":true}'),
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
		if worked, err := s.Purge(ctx, noHold(func(context.Context, string, string) error { return nil })); !worked || err != nil {
			t.Fatalf("purge %t %v", worked, err)
		}
	}
	assertPurgeRows(t, s, 0)
	var reserved, speech, fresh, metered float64
	if err := s.pool.QueryRow(ctx, `SELECT max(seconds) FILTER (WHERE request_key='monthly:2026-12'),
 max(seconds) FILTER (WHERE request_key='speech:2026-12'), max(seconds) FILTER (WHERE request_key='fresh:2026-12'),
 max(seconds) FILTER (WHERE request_key='metered:2026-12') FROM session_audio_reservations`).Scan(&reserved, &speech, &fresh, &metered); err != nil {
		t.Fatal(err)
	}
	if fresh != 360 || metered != 360 {
		t.Fatalf("fresh %v, metered %v", fresh, metered)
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
 VALUES ('owner','chunk',1,2,'silent',now()-interval '9 hours',now()-interval '3 hours');`); err != nil {
		t.Fatal(err)
	}
	a, err := s.OldestPendingAges(ctx)
	if err != nil || a.Account.Truncate(time.Hour) != time.Hour || a.Conversation.Truncate(time.Hour) != 2*time.Hour || a.Staging.Truncate(time.Hour) != 3*time.Hour || a.Oldest() != a.Staging {
		t.Fatalf("ages: %+v %v", a, err)
	}
}

// Cleanup that a refusal schedules is new work, however long ago the chunk settled.
func TestRefusalStartsThePurgeAgeOfAnOldChunk(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s) VALUES ('owner','s',1,3);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,settled_at,object_uri,object_generation,staging_purge_if_refused_at)
		VALUES ('owner','kept','s',1,2,'complete',now()-interval '9 days','gs://fixture/kept',1,NULL),
			('owner','deferred','s',2,3,'failed',now()-interval '9 days','gs://fixture/deferred',1,now()-interval '9 days')`); err != nil {
		t.Fatal(err)
	}
	if err := s.Apply(ctx, Notice{UID: "owner", Revision: time.Unix(1234, 0), Refused: true, PurgeStaging: true}); err != nil {
		t.Fatal(err)
	}
	var due int
	if err := s.pool.QueryRow(ctx, "SELECT count(*) FROM session_chunks WHERE staging_purge_at<=statement_timestamp()").Scan(&due); err != nil || due != 2 {
		t.Fatalf("chunks due = %d, %v; want 2", due, err)
	}
	if ages, err := s.OldestPendingAges(ctx); err != nil || ages.Staging > time.Hour {
		t.Fatalf("staging age = %v, %v; want it to start at the refusal", ages.Staging, err)
	}
}

// A worker that still holds a lease can write its result until the lease ends.
func TestAccountPurgeWaitsForLeasedWork(t *testing.T) {
	for name, refusedFirst := range map[string]bool{"deletion": false, "refusal before the deletion": true} {
		t.Run(name, func(t *testing.T) {
			s := openTestStore(t)
			ctx := t.Context()
			if _, err := s.pool.Exec(ctx, `
				INSERT INTO queue_tenants(uid) VALUES ('owner');
				INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES ('owner','s','conv',1,20);
				INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,
					object_generation,reservation,reserved_at,authorized_at,lease_until)
				VALUES ('owner','c','s',1,2,'reserved','gpu','gs://fixture/c',1,'1',now(),now(),now()+interval '5 minutes')`); err != nil {
				t.Fatal(err)
			}
			notice := Notice{UID: "owner", Revision: time.Unix(1234, 0), Refused: true}
			if refusedFirst {
				if err := s.Apply(ctx, notice); err != nil {
					t.Fatal(err)
				}
			}
			notice.Revision, notice.Deleting = time.Unix(1235, 0), true
			if err := s.Apply(ctx, notice); err != nil {
				t.Fatal(err)
			}
			erase := noHold(func(context.Context, string, string) error {
				t.Error("erased while the leased work could still write")
				return nil
			})
			if worked, err := s.Purge(ctx, erase); worked || err != nil {
				t.Fatalf("purge before the lease ended: %t %v", worked, err)
			}
			var early bool
			if err := s.pool.QueryRow(ctx, "SELECT retry_at<now()+interval '4 minutes' FROM session_privacy_purges").Scan(&early); err != nil || early {
				t.Fatalf("purge due before the lease ends: %v", err)
			}
		})
	}
}

// A large purge takes a new gate, and so a new hold read, for every slice. A hold stops the rest.
func TestLargePurgeReadsTheHoldForEverySlice(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if err := s.Apply(ctx, Notice{UID: "owner", Revision: time.Unix(1234, 0), Refused: true, Deleting: true}); err != nil {
		t.Fatal(err)
	}
	var reads, slices, released int
	e := Eraser{
		Begin: func(context.Context, string) (bool, func(context.Context) error, error) {
			reads++
			return reads > 2, func(context.Context) error { released++; return nil }, nil
		},
		Remove: func(context.Context, string, string) error { slices++; return ErrMore },
	}
	for range 4 {
		if _, err := s.Purge(ctx, e); err != nil {
			t.Fatal(err)
		}
	}
	var reason string
	if err := s.pool.QueryRow(ctx, "SELECT wait_reason FROM session_privacy_purges WHERE finished_at IS NULL").Scan(&reason); err != nil {
		t.Fatal(err)
	}
	if reads != 3 || slices != 2 || released != 2 || reason != string(WaitHeld) {
		t.Fatalf("reads=%d slices=%d released=%d reason=%s", reads, slices, released, reason)
	}
}

func TestCloseWaitsForUnfinishedSpeechThenPurgesOnlyItsRange(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	exec := func(sql string) {
		t.Helper()
		if _, err := s.pool.Exec(ctx, sql); err != nil {
			t.Fatal(err)
		}
	}
	exec(`INSERT INTO queue_tenants(uid) VALUES ('owner'),('other');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed)
			VALUES ('owner','s','conv',1000,1300,1,1),('owner','next','keep',5000,5100,1,1),('other','s','conv',1000,1300,1,1);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state)
			VALUES ('owner','done','s',1000,1200,'complete'),('owner','late','s',1200,1300,'pending')`)
	check := func(step string, want bool) {
		t.Helper()
		closed, err := s.CloseConversation(ctx, "owner", "conv")
		var marked int
		if countErr := s.pool.QueryRow(ctx, "SELECT count(*) FROM sessions WHERE closed_at IS NOT NULL").Scan(&marked); countErr != nil {
			t.Fatal(countErr)
		}
		if err != nil || closed != want || (marked == 1) != want {
			t.Fatalf("%s: closed=%t marked=%d %v, want %t", step, closed, marked, err, want)
		}
	}
	check("waiting for compute", false)
	exec("UPDATE session_chunks SET state='reserved',lease_until=clock_timestamp()+interval '1 minute' WHERE chunk_key='late'")
	check("being transcribed", false)
	exec("UPDATE session_chunks SET state='complete',lease_until=NULL WHERE chunk_key='late'; UPDATE sessions SET revision=2,dirty_since=clock_timestamp() WHERE uid='owner' AND session_id='s'")
	check("words not published", false)
	exec("UPDATE sessions SET dirty_since=clock_timestamp()-interval '8 days' WHERE uid='owner' AND session_id='s'")
	check("nothing could publish the words for a week", true)
	exec("UPDATE sessions SET flushed=2,dirty_since=NULL WHERE uid='owner' AND session_id='s'")
	check("asked again", true)

	if err := s.EnqueueConversation(ctx, "owner", "conv"); err != nil {
		t.Fatal(err)
	}
	remove := func(context.Context, string, string) error { return nil }
	for range 2 {
		if worked, err := s.Purge(ctx, noHold(remove)); !worked || err != nil {
			t.Fatalf("purge: %t %v", worked, err)
		}
	}
	var left int
	if err := s.pool.QueryRow(ctx, "SELECT (SELECT count(*) FROM sessions WHERE uid='owner' AND session_id='s')+(SELECT count(*) FROM session_chunks)").Scan(&left); err != nil || left != 0 {
		t.Fatalf("a finished deletion kept %d rows: %v", left, err)
	}
	for _, tc := range []struct {
		start, end float64
		refused    bool
	}{{1300, 1400, false}, {900, 1000, false}, {1000, 1200, true}, {1250, 1350, true}} {
		err := s.Admit(ctx, "owner", []Capture{{Start: tc.start, End: tc.end}}, 120, func() error { return nil })
		if errors.Is(err, queue.ErrErased) != tc.refused || (err != nil && !tc.refused) {
			t.Errorf("audio %v-%v: %v, want refused %t", tc.start, tc.end, err, tc.refused)
		}
	}
}

func TestOwnerPurgeErasesPendingSpeechAndReadClock(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) VALUES ('owner');
 INSERT INTO owner_usage(uid) VALUES ('owner');
 INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds) VALUES
 ('owner','monthly:2026-12','2026-12','processing',30),('owner','claimat:recordings','','none',100);
 INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s) VALUES ('owner','s',0,40);
 INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,speech_seconds,metadata)
 VALUES ('owner','spoken','s',0,40,'complete',30,'{"free_period":"2026-12","free_reserved":40,"speech_due":true}');`); err != nil {
		t.Fatal(err)
	}
	if err := s.Apply(ctx, Notice{UID: "owner", Revision: time.Unix(1234, 0), Deleting: true, Refused: true}); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		if worked, err := s.Purge(ctx, noHold(func(context.Context, string, string) error { return nil })); !worked || err != nil {
			t.Fatalf("purge %v %v", worked, err)
		}
	}
	assertPurgeRows(t, s, 0)
	var n int
	if err := s.pool.QueryRow(ctx, "SELECT count(*) FROM session_audio_reservations").Scan(&n); err != nil || n != 0 {
		t.Fatalf("remaining receipts %d %v", n, err)
	}
}

// A fresh external upload is fenced and erased on the first two purge steps,
// without advancing the clock or waiting for a bucket lifecycle deadline.
func TestOwnerErasureIgnoresStagingAge(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
        INSERT INTO queue_tenants(uid) VALUES ('owner');
        INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES ('owner','s','conv',1,2);
        INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,kind,received_at)
        VALUES ('owner','fresh','s',1,2,'pending','external_upload',statement_timestamp());`); err != nil {
		t.Fatal(err)
	}
	if err := s.EnqueueConversation(ctx, "owner", "conv"); err != nil {
		t.Fatal(err)
	}
	var removed []string
	erase := noHold(func(_ context.Context, uid, key string) error {
		removed = append(removed, uid+"/"+key)
		return nil
	})
	for range 2 {
		if worked, err := s.Purge(ctx, erase); !worked || err != nil {
			t.Fatalf("purge: %t %v", worked, err)
		}
	}
	if !slices.Equal(removed, []string{"owner/fresh"}) {
		t.Fatalf("removed %v", removed)
	}
	assertPurgeRows(t, s, 0)
}
