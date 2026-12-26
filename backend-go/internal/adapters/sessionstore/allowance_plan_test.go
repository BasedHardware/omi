package sessionstore

import (
	"strings"
	"testing"

	"github.com/jackc/pgx/v5"
)

func TestAllowanceHistoryPlans(t *testing.T) {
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
	check := func(index, sql string, args ...any) {
		t.Helper()
		rows, err := s.pool.Query(ctx, "EXPLAIN "+sql, args...)
		if err != nil {
			t.Fatal(err)
		}
		plan, err := pgx.CollectRows(rows, pgx.RowTo[string])
		if err != nil {
			t.Fatal(err)
		}
		if !strings.Contains(strings.Join(plan, " "), index) {
			t.Fatalf("missing %s in %v", index, plan)
		}
	}
	check("session_unsettled_free", settleReservedSQL, "owner", "2026-12", "monthly:2026-12")
	check("session_cover_candidates", coverDueSQL, "", 100)
	check("session_speech_due", dueSQL, "owner")
}
