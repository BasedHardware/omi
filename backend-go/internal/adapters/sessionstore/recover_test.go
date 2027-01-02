package sessionstore

import (
	"strings"
	"testing"
)

// The walk reads the table in storage order, a bounded range at a time.
func TestRecoveryRangePlan(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('owner');
 INSERT INTO session_chunks(uid,chunk_key,capture_start_s,capture_end_s,state)
 SELECT 'owner',n::text,1,2,'silent' FROM generate_series(1,20000)n;
 ANALYZE session_chunks`); err != nil {
		t.Fatal(err)
	}
	rows, err := s.pool.Query(ctx, "EXPLAIN (COSTS OFF) "+recoveryRange, tid(100), tid(200))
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
	if rows.Err() != nil || !strings.Contains(plan, "Tid Range Scan on session_chunks") {
		t.Fatalf("unbounded range: %v\n%s", rows.Err(), plan)
	}
}
