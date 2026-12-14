package sessionprivacy

import (
	"strings"
	"testing"
	"time"
)

func TestPublicationPageMatchesReplayEligibility(t *testing.T) {
	if !strings.Contains(publicationSchema, publicationEligibility) {
		t.Fatal("workerd's eligibility predicate diverged from the replay function")
	}
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('a'),('b'),('c');
		INSERT INTO session_owner_privacy(uid,revision,generation,refused,deleting,memo_token)
			VALUES ('a',now(),1,true,false,'token');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,last_chunk_at)
			SELECT 'a',i::text,1,2,now()-interval '1 day' FROM generate_series(1,256) i;
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,last_chunk_at)
			VALUES ('b','fresh',1,EXTRACT(EPOCH FROM now())-600,now()),
			       ('c','old',1,EXTRACT(EPOCH FROM now())-601,now());
	`); err != nil {
		t.Fatal(err)
	}
	var cursor PublicationCursor
	for i := range 3 {
		rows, next, err := s.PublicationPage(ctx, time.Now(), cursor)
		if err != nil {
			t.Fatal(err)
		}
		if next == cursor {
			t.Fatal("cursor did not advance past refused owners")
		}
		cursor = next
		if i == 2 && len(rows) != 2 {
			t.Fatalf("eligible rows after refused prefix = %d", len(rows))
		}
		for _, r := range rows {
			if r.UID == "a" || r.Fresh != (r.UID == "b") {
				t.Fatal("incorrect privacy or fresh classification")
			}
		}
	}
}

func TestPublicationPageBoundsDiscovery(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('large');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,last_chunk_at,dirty_since,last_result_at,revision)
			SELECT 'large', i::text,1,2,t,t,t,1
			FROM generate_series(1,20000) i, LATERAL (SELECT now()-i*interval '1 second' AS t) times;
		ANALYZE sessions;
	`); err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	page, _, err := s.PublicationPage(ctx, now, PublicationCursor{})
	if err != nil || len(page) < 128 || len(page) > 512 {
		t.Fatalf("discovery returned %d rows, %v", len(page), err)
	}
	rows, err := s.pool.Query(ctx, "EXPLAIN (ANALYZE,BUFFERS,COSTS OFF) "+publicationPageSQL, now, "", "", time.Time{}, now)
	if err != nil {
		t.Fatal(err)
	}
	defer rows.Close()
	var plan strings.Builder
	for rows.Next() {
		var line string
		if err := rows.Scan(&line); err != nil {
			t.Fatal(err)
		}
		plan.WriteString(line + "\n")
	}
	if err := rows.Err(); err != nil {
		t.Fatal(err)
	}
	t.Log(plan.String())
	for _, idx := range []string{"sessions_pkey", "session_flush_due", "session_idle"} {
		if !strings.Contains(plan.String(), idx) {
			t.Errorf("missing bounded index walk on %s", idx)
		}
	}
}
