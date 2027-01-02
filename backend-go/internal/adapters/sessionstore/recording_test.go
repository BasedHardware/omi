package sessionstore

import (
	"errors"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	projection "github.com/BasedHardware/omi/backend-go/internal/recording"
	"github.com/BasedHardware/omi/backend-go/internal/recording/rules"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestRecordingConcurrentDeliveryAndCascade(t *testing.T) {
	t.Parallel()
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

func TestPreservedChunkEvidence(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	exe := func(query string) {
		t.Helper()
		if _, err := s.pool.Exec(ctx, query); err != nil {
			t.Fatal(err)
		}
	}
	exe(`INSERT INTO queue_tenants(uid) VALUES('owner');
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES('owner','s','c',1,2);
 INSERT INTO session_chunks(uid,session_id,chunk_key,state,ready_at,allowance_deadline,object_uri,object_generation,capture_start_s,capture_end_s)
 VALUES('owner','s','key','pending','infinity',NULL,'gs://fixture/session-held/owners/hash/key/audio',8,1,2);
 INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES('owner',now(),1,'test',false,false);
 UPDATE session_chunks SET metadata='{"privacy_generation":1}'`)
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

func TestDueLateFrameReopens(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		for i, state := range []rules.State{rules.Sealed, rules.Open} {
			if e := projection.Deliver(ctx, s, a, "c", projection.Fact{ID: projection.FactID(state), State: state, Engine: "go", At: time.Unix(int64(i+1), 0)}); e != nil {
				return e
			}
			rows, e := s.ClaimRecordings(ctx)
			if e != nil || len(rows) != 1 || rows[0].State != string(state) {
				t.Fatalf("claim %v err %v", rows, e)
			}
			if i == 1 {
				if e = s.FinishRecording(ctx, a, rows[0], "words_saved"); e != nil {
					return e
				}
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}
