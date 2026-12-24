package sessionstore

import (
	"strings"
	"testing"
)

func TestRecoveryPagePlan(t *testing.T) {
	s, _ := testStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('owner');
 INSERT INTO session_chunks(uid,chunk_key,capture_start_s,capture_end_s,state)
 SELECT 'owner',n::text,1,2,'silent' FROM generate_series(1,20000)n;
 ANALYZE session_chunks`); err != nil {
		t.Fatal(err)
	}
	rows, err := s.pool.Query(ctx, "EXPLAIN (ANALYZE, COSTS OFF) "+recoveryPage, "owner", "123")
	if err != nil {
		t.Fatal(err)
	}
	defer rows.Close()
	var plan string
	for rows.Next() {
		var line string
		if err := rows.Scan(&line); err != nil {
			t.Fatal(err)
		}
		plan += line + "\n"
	}
	t.Log(plan)
	if rows.Err() != nil || !strings.Contains(plan, "Index Scan using session_chunks_pkey") || strings.Contains(plan, "Seq Scan on session_chunks") {
		t.Fatal("unbounded page", rows.Err())
	}
}
