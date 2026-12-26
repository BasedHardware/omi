package sessionstore

import (
	"strings"
	"testing"
)

func TestSpeechBacklog(t *testing.T) {
	s, _ := testStore(t)
	ctx := t.Context()
	check := func(want int64, age float64) {
		t.Helper()
		n, seconds, err := s.SpeechBacklog(ctx)
		if err != nil || n != want || seconds < age || seconds > age+60 || (want == 0 && seconds != 0) {
			t.Fatalf("rows %d, age %v, err %v", n, seconds, err)
		}
	}
	check(0, 0)
	if _, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) VALUES ('owner');
 INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,last_chunk_at)
 VALUES ('owner','one',1,2,now());
 INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,
    state,route,object_uri,object_generation,metadata,settled_at)
 SELECT 'owner','one',i,i,i+1,'complete','gpu','gs://fixture/audio',1,
    CASE WHEN i<=13 THEN '{"speech_due":30}'::jsonb ELSE '{}'::jsonb END,
    statement_timestamp()-CASE WHEN i=1 THEN interval '1 hour' WHEN i=2 THEN interval '2 hours'
    WHEN i<=13 THEN interval '4 hours' ELSE interval '1 day' END
 FROM generate_series(1,10000) i;
 ANALYZE session_chunks`); err != nil {
		t.Fatal(err)
	}
	// Count chunks beyond the resolver's owner cursor and batch size.
	s.speechAfter = "zzzz"
	check(12, 14400)
	var plan string
	if err := s.pool.QueryRow(ctx, "EXPLAIN (FORMAT JSON) "+speechBacklogSQL).Scan(&plan); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(plan, "session_speech_due") {
		t.Fatal("missed the partial speech index")
	}
	if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET metadata=metadata-'speech_due' WHERE metadata ? 'speech_due'`); err != nil {
		t.Fatal(err)
	}
	check(0, 0)
}
