package sessionprivacy

import (
	"context"
	"fmt"
	"testing"
	"time"
)

// A refusal changes an owner's chunks in several steps. It takes all of them by key first, as other writers do,
// though the table holds them in the opposite order and each step wants others.
func TestARefusalLocksTheOwnersChunksInOrder(t *testing.T) {
	s := openTestStore(t)
	ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
	defer cancel()
	if _, err := s.pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('owner') ON CONFLICT DO NOTHING;
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES ('owner','s','s',1,2)`); err != nil {
		t.Fatal(err)
	}
	for i, state := range []string{"pending", "complete", "failed", "pending", "complete"} {
		if _, err := s.pool.Exec(ctx, `INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,object_generation,settled_at)
			VALUES ('owner',$1,'s',1,2,$2,'gpu','gs://b/a',1,CASE WHEN $2<>'pending' THEN now() END)`, fmt.Sprintf("%064d", 9-i), state); err != nil {
			t.Fatal(err)
		}
	}
	lowest, err := s.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = lowest.Exec(ctx, "SELECT FROM session_chunks WHERE chunk_key=$1 FOR UPDATE", fmt.Sprintf("%064d", 5)); err != nil {
		t.Fatal(err)
	}
	done := make(chan error, 1)
	go func() {
		done <- s.Apply(ctx, Notice{UID: "owner", Revision: time.Unix(1, 0).UTC(), Refused: true, PurgeStaging: true})
	}()
	for waiting := false; !waiting; time.Sleep(10 * time.Millisecond) {
		if err = s.pool.QueryRow(ctx, `SELECT EXISTS (SELECT FROM pg_stat_activity
			WHERE datname=current_database() AND wait_event_type='Lock')`).Scan(&waiting); err != nil {
			t.Fatal(err)
		}
	}
	var free int
	if err = s.pool.QueryRow(ctx, "SELECT count(*) FROM (SELECT FROM session_chunks WHERE uid='owner' FOR UPDATE SKIP LOCKED) c").Scan(&free); err != nil || free != 4 {
		t.Errorf("%d of 4 later chunks are free while the first one is waited for: %v", free, err)
	}
	if err = lowest.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	if err = <-done; err != nil {
		t.Fatal(err)
	}
	var due int
	if err = s.pool.QueryRow(ctx, "SELECT count(*) FROM session_chunks WHERE staging_purge_at IS NOT NULL AND state<>'pending'").Scan(&due); err != nil || due != 5 {
		t.Fatalf("%d of 5 copies are due for cleanup: %v", due, err)
	}
}

func TestRepeatedPrivacyNoticeSkipsPublishedHistory(t *testing.T) {
	for _, refused := range []bool{false, true} {
		t.Run(fmt.Sprint(refused), func(t *testing.T) {
			s := openTestStore(t)
			ctx := t.Context()
			notice := Notice{UID: "owner", Revision: time.Unix(1, 0).UTC(), Refused: refused, PurgeStaging: true}
			if _, err := s.pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('owner');
				INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,revision,flushed)
					VALUES ('owner','s',1,2,1,1);
				INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,
					object_uri,object_generation,settled_at,result,result_revision)
					VALUES ('owner','published','s',1,2,'complete','gpu','gs://b/a',1,now(),'{}',1)`); err != nil {
				t.Fatal(err)
			}
			if err := s.Apply(ctx, notice); err != nil {
				t.Fatal(err)
			}
			tx, err := s.pool.Begin(ctx)
			if err != nil {
				t.Fatal(err)
			}
			t.Cleanup(func() {
				if rollbackErr := tx.Rollback(context.Background()); rollbackErr != nil {
					t.Error(rollbackErr)
				}
			})
			var key string
			if err = tx.QueryRow(ctx, "SELECT chunk_key FROM session_chunks WHERE staging_purge_at IS NOT NULL FOR UPDATE").Scan(&key); err != nil {
				t.Fatal(err)
			}
			short, cancel := context.WithTimeout(ctx, 2*time.Second)
			defer cancel()
			if err := s.Apply(short, notice); err != nil {
				t.Fatal(err)
			}
		})
	}
}
