package sessionstore

import (
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

// The index of session_audio_age_wide.sql comes second, beside migration 026's. A claim's walk then takes it and reads no
// piece, and without it takes the other one.
func TestAudioAgeWideIndexHoldsWhatTheWalkReads(t *testing.T) {
	s, _ := testStore(t)
	wide, err := os.ReadFile("session_audio_age_wide.sql")
	if err != nil {
		t.Fatal(err)
	}
	run := func(statements ...string) {
		t.Helper()
		for _, sql := range statements {
			if _, err := s.pool.Exec(t.Context(), sql); err != nil {
				t.Fatalf("%.60s: %v", sql, err)
			}
		}
	}
	now := time.Date(2026, 12, 29, 12, 0, 0, 0, time.UTC)
	walksOver := func(index string) {
		t.Helper()
		rows, err := s.pool.Query(t.Context(), "EXPLAIN "+waitingPieces+" ORDER BY written LIMIT $5", AudioLeaveOut{}.args(now, audioPlacePage, now)...)
		if err != nil {
			t.Fatal(err)
		}
		plan, err := pgx.CollectRows(rows, pgx.RowTo[string])
		if err != nil || !strings.Contains(strings.Join(plan, "\n")+" ", index+" on session_chunks c ") {
			t.Fatal(index, strings.Join(plan, "\n"), err)
		}
	}
	run(`INSERT INTO queue_tenants(uid) VALUES ('owner')`,
		`INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,last_chunk_at,audio_retry_at)
			SELECT 'owner',i::text,1,2,now(),'2026-12-29'::timestamptz FROM generate_series(1,1000) i`,
		`INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,state,result,object_uri,object_generation)
			SELECT 'owner',i::text,i||'/'||k,k,k+1,'complete',jsonb_build_object('text',repeat('word',100)),'gs://fixture/audio',1700000000000000+i
			FROM generate_series(1,1000) i,generate_series(1,10) k`,
		`VACUUM ANALYZE sessions`, `VACUUM ANALYZE session_chunks`)
	walksOver("Index Scan using session_audio_age")
	run(string(wide), `VACUUM ANALYZE session_chunks`)
	walksOver("Index Only Scan using session_audio_age_wide")
	if err := s.Migrate(t.Context()); err != nil {
		t.Fatal(err)
	}
	run(`DROP INDEX CONCURRENTLY session_audio_age_wide`)
	walksOver("Index Scan using session_audio_age")
}
