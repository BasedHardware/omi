package sessionstore

import (
	"strings"
	"testing"

	"github.com/jackc/pgx/v5"
)

func TestSeededRecordingsSkipChunkProbes(t *testing.T) {
	s, _ := testStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) VALUES ('owner');
 INSERT INTO sessions(uid,session_id,target_conversation_id,kind,capture_start_s,capture_end_s,last_chunk_at,summary_at)
 SELECT 'owner',i,i,'native_record',1,2,now(),now() FROM generate_series(1,1000) i;
 INSERT INTO session_record_retention(uid,conversation_id,blocked) SELECT uid,session_id,false FROM sessions;
 ANALYZE sessions; ANALYZE session_record_retention`); err != nil {
		t.Fatal(err)
	}
	rows, err := s.pool.Query(ctx, "EXPLAIN (ANALYZE, TIMING OFF) "+unseededSQL, nil, "", "", 500)
	if err != nil {
		t.Fatal(err)
	}
	plan, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		t.Fatal(err)
	}
	for _, line := range plan {
		if strings.Contains(line, " on session_chunks ") && !strings.Contains(line, "never executed") {
			t.Fatal(line)
		}
	}
}
