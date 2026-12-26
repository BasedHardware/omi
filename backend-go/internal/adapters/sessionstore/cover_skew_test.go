package sessionstore

import (
	"context"
	"fmt"
	"testing"
)

// A drained seal and many expired chunks used to cause a full owner scan per chunk.
func TestCoverDueSkew(t *testing.T) {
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
	var plan []struct {
		Millis float64 `json:"Execution Time"`
		Plan   struct {
			Hits  int `json:"Shared Hit Blocks"`
			Reads int `json:"Shared Read Blocks"`
		}
	}
	err = s.pool.QueryRow(ctx, "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+coverDueSQL, "", 50).Scan(&plan)
	if err != nil {
		t.Fatal(err)
	}
	blocks := plan[0].Plan.Hits + plan[0].Plan.Reads
	t.Logf("first page: %d shared blocks, %.3f ms", blocks, plan[0].Millis)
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
