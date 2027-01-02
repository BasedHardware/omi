package sessionstore

import (
	"context"
	"fmt"
	"testing"
	"time"
)

// A drained seal and many expired chunks used to cause a full owner scan per chunk.
func TestCoverDueSkew(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	ctx := t.Context()
	_, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) SELECT 'u'||lpad(n::text,4,'0') FROM generate_series(1,500) n;
 INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s) SELECT uid,'one',1,2 FROM queue_tenants;
 INSERT INTO session_engine_seals VALUES ('u0001',1);
 INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,state,route,object_uri,object_generation,allowance_deadline,settled_at)
 SELECT uid,'one',i,i,i+1,'failed','gpu','gs://fixture/audio',1,now()-interval '1 hour',now()
 FROM queue_tenants CROSS JOIN LATERAL generate_series(1,CASE WHEN uid='u0001' THEN 3000 ELSE 2 END) i;
 ANALYZE sessions; ANALYZE session_chunks; ANALYZE session_engine_seals`)
	if err != nil {
		t.Fatal(err)
	}
	// Bound work independently of cache warmth and machine speed. On PostgreSQL 16
	// the correlated scan touched over 280,000 blocks, the page plan under 10,000.
	blocks := coverPageBlocks(t, s, "")
	if blocks > 30000 {
		t.Fatalf("first page touched %d blocks", blocks)
	}

	// The first owner is sealed and drained. Check every later owner exactly
	// once, including after a cancelled second request and a final empty page.
	after := ""
	want := 2
	for {
		if after == "u0050" {
			cancelled, cancel := context.WithCancel(ctx)
			cancel()
			if _, _, err := s.CoverDue(cancelled, after, 50); err == nil {
				t.Fatal("cancelled call succeeded")
			}
		}
		due, next, err := s.CoverDue(ctx, after, 50)
		if err != nil {
			t.Fatal(err)
		}
		for _, owner := range due {
			if owner.UID != fmt.Sprintf("u%04d", want) {
				t.Fatalf("got %s, want owner %d", owner.UID, want)
			}
			want++
		}
		if next == "" {
			break
		}
		if next != fmt.Sprintf("u%04d", want-1) || next <= after {
			t.Fatalf("unexpected cursor %q after %q", next, after)
		}
		after = next
	}
	if want != 501 {
		t.Fatalf("stopped at %d", want)
	}

	// Newer unsettled work does not keep the sealed epoch open. Work
	// inside that epoch does, even when it is not itself due for review.
	check := func(update string, want int) {
		t.Helper()
		if _, err := s.pool.Exec(ctx, update); err != nil {
			t.Fatal(err)
		}
		due, next, err := s.CoverDue(ctx, "", 1)
		if err != nil || len(due) != want || next != "u0001" {
			t.Fatalf("first owner = %v %q %v", due, next, err)
		}
	}
	check(`UPDATE session_chunks SET metadata='{"engine_epoch":2}' WHERE uid='u0001' AND chunk_key='1'`, 1)
	check(`UPDATE session_chunks SET state='pending',settled_at=NULL,allowance_deadline=NULL WHERE uid='u0001' AND chunk_key='1'`, 0)
	check(`UPDATE session_chunks SET metadata=NULL WHERE uid='u0001' AND chunk_key='1'`, 1)
}

// The first owner after a saved cursor has many sessions and unrelated
// deletion and retention records. An owner-only join scans them per chunk.
func TestCoverDueLate(t *testing.T) {
	s, _ := testStore(t)
	ctx := t.Context()
	_, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) SELECT 'u'||lpad(n::text,5,'0') FROM generate_series(1,5000) n;
 INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s)
 SELECT uid,i,1,2 FROM queue_tenants CROSS JOIN LATERAL generate_series(1,CASE WHEN uid='u04901' THEN 3000 ELSE 1 END) i;
 INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,state,route,object_uri,object_generation,allowance_deadline,settled_at)
 SELECT uid,session_id,session_id,1,2,'failed','gpu','gs://fixture/audio',1,now()-interval '1 hour',now()
 FROM sessions;
 INSERT INTO session_privacy_purges(uid,conversation_id) SELECT uid,'other'||session_id FROM sessions;
 INSERT INTO session_record_retention(uid,conversation_id,blocked) SELECT uid,'other'||session_id,true FROM sessions;
 ANALYZE session_privacy_purges; ANALYZE session_record_retention;
 ANALYZE sessions; ANALYZE session_chunks;`)
	if err != nil {
		t.Fatal(err)
	}
	// A short deadline makes the former quadratic scan fail on a small fixture.
	bounded, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	due, next, err := s.CoverDue(bounded, "u04900", 50)
	if err != nil || len(due) != 50 || next != "u04950" {
		t.Fatalf("late page: %d owners, next %q, err %v", len(due), next, err)
	}
	if blocks := coverPageBlocks(t, s, "u04900"); blocks > 100000 {
		t.Fatalf("late page touched %d blocks", blocks)
	}

	// Retry the same cursor after cancellation. A completed owner purge must
	// not hide new audio, but completed per-record purges still apply.
	_, err = s.pool.Exec(ctx, `
 UPDATE sessions SET conversation_id='conversation',target_conversation_id='target' WHERE uid>'u04950';
 INSERT INTO session_privacy_purges(uid,conversation_id,finished_at) VALUES
 ('u04951','1',now()),('u04952','conversation',now()),('u04953','target',now()),('u04954','',NULL),('u04955','',now());
 INSERT INTO session_record_retention(uid,conversation_id,blocked) VALUES
 ('u04956','1',true),('u04957','conversation',true),('u04958','target',true),('u04959','target',false)`)
	if err != nil {
		t.Fatal(err)
	}
	cancelled, stop := context.WithCancel(ctx)
	stop()
	if _, _, cancelErr := s.CoverDue(cancelled, next, 50); cancelErr == nil {
		t.Fatal("cancelled listing succeeded")
	}
	due, next, err = s.CoverDue(ctx, next, 50)
	if err != nil || next != "u05000" || len(due) != 43 {
		t.Fatalf("resume: %d owners, next %q, err %v", len(due), next, err)
	}
	for i, o := range due {
		want := 4958 + i
		if i == 0 {
			want = 4955
		}
		if o.UID != fmt.Sprintf("u%05d", want) {
			t.Fatalf("unexpected owner %s at %d", o.UID, i)
		}
	}
}

func coverPageBlocks(t *testing.T, s *Store, after string) int {
	t.Helper()
	ctx := t.Context()
	var plan []struct {
		Millis float64 `json:"Execution Time"`
		Plan   struct {
			Hits  int `json:"Shared Hit Blocks"`
			Reads int `json:"Shared Read Blocks"`
		}
	}
	err := s.pool.QueryRow(ctx, "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+coverDueSQL, after, s.locked.From, s.locked.Until, 50).Scan(&plan)
	if err != nil {
		t.Fatal(err)
	}
	blocks := plan[0].Plan.Hits + plan[0].Plan.Reads
	t.Logf("page: %d shared blocks, %.3f ms", blocks, plan[0].Millis)
	return blocks
}
