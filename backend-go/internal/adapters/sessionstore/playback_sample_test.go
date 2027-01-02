package sessionstore

import (
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

func TestPlaybackSamplePlan(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	ctx := t.Context()
	now := time.Date(2026, 12, 28, 12, 0, 0, 0, time.UTC)
	if _, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) VALUES ('a');
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,last_result_at)
 SELECT 'a',i::text,i::text,0,1,1,1,'2026-12-27' FROM generate_series(1,5000) i;
 INSERT INTO session_chunks(uid,session_id,chunk_key,state,capture_start_s,capture_end_s,received_at,audio_state,result,object_uri,object_generation)
 SELECT 'a',(1+i%5000)::text,i::text,'complete',0,1,
 CASE WHEN i<=40000 THEN '2026-11-01'::timestamptz ELSE '2026-12-27 12:00Z'::timestamptz END,
 CASE WHEN i<=40000 THEN 'conflict' END,'{}','gs://test',1 FROM generate_series(1,42000) i;
 ANALYZE session_chunks; ANALYZE sessions`); err != nil {
		t.Fatal(err)
	}
	// The covering index must be enough: a later release drops the other one.
	if _, err := s.pool.Exec(ctx, "DROP INDEX session_audio_age"); err != nil {
		t.Fatal(err)
	}
	rows, err := s.pool.Query(ctx, "EXPLAIN (ANALYZE,BUFFERS) "+playbackSampleSQL, now, now.AddDate(0, 0, -14), now.AddDate(0, 0, -12))
	if err != nil {
		t.Fatal(err)
	}
	lines, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		t.Fatal(err)
	}
	plan := strings.Join(lines, "\n")
	if !strings.Contains(plan, "Index Scan using session_audio_age_cover") || strings.Contains(plan, "Seq Scan on session_chunks") || strings.Contains(plan, "Seq Scan on sessions") {
		t.Fatal(plan)
	}
	for _, line := range lines {
		if strings.Contains(line, "session_audio_age") || strings.Contains(line, "Execution Time") || strings.Contains(line, "Limit ") {
			t.Log(line)
		}
	}
	sample, err := s.PlaybackSample(ctx, now)
	if err != nil || sample.Unmarked != 16 || sample.Expiring != 0 {
		t.Fatal(sample, err)
	}
}
