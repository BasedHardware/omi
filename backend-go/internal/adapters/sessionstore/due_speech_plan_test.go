package sessionstore

import (
	"strings"
	"testing"

	"github.com/jackc/pgx/v5"
)

func TestDueSpeechPlan(t *testing.T) {
	s, _ := testStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) VALUES ('owner');
 INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,last_chunk_at)
 VALUES ('owner','one',1,2,now());
 INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,
    state,route,object_uri,object_generation,metadata,settled_at)
 SELECT 'owner','one',i,i,i+1,'complete','gpu','gs://fixture/audio',1,
    '{"free_period":"2026-12","free_settled":true}',now() FROM generate_series(1,10000) i;
 ANALYZE sessions; ANALYZE session_chunks`); err != nil {
		t.Fatal(err)
	}
	for _, query := range []string{dueSQL,
		"SELECT sum(" + reservedBalance + ") FROM session_audio_reservations r WHERE uid=$1 AND period='2026-12'",
	} {
		rows, err := s.pool.Query(ctx, "EXPLAIN "+query, "owner")
		if err != nil {
			t.Fatal(err)
		}
		plan, err := pgx.CollectRows(rows, pgx.RowTo[string])
		if err != nil {
			t.Fatal(err)
		}
		if !strings.Contains(strings.Join(plan, " "), "session_speech_due") {
			t.Fatalf("missing session_speech_due in %v", plan)
		}
	}
}
