package sessionprivacy

import (
	"slices"
	"strings"
	"testing"
	"time"
)

func TestPublicationPageMatchesReplayEligibility(t *testing.T) {
	if !strings.Contains(publicationParkedSchema, publicationEligibility) {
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
	rows, err := s.pool.Query(ctx, "EXPLAIN (ANALYZE,BUFFERS,COSTS OFF) "+publicationPageSQL, PublicationCursor{}.args(now)...)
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

// A parked chunk (free-plan allowance or unfunded hold) cannot be claimed, so
// it must not open a processing placeholder. Results, released compute and the
// existing GPU entitlement rule still decide Initialize as before, and parked
// work never lets the drain branch retire an existing placeholder.
func TestPublicationSkipsParkedCompute(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid,entitlement_check_at) VALUES ('free',NULL),('gated',now());
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,dirty_since,last_result_at)
			VALUES ('free','parked',NULL,1,2,0,0,NULL,NULL),
			       ('free','deadline',NULL,1,2,0,0,NULL,NULL),
			       ('free','infinite',NULL,1,2,0,0,NULL,NULL),
			       ('free','released',NULL,1,2,0,0,NULL,NULL),
			       ('free','mixed',NULL,1,2,0,0,NULL,NULL),
			       ('free','results',NULL,1,2,1,0,now(),now()),
			       ('free','reserved',NULL,1,2,0,0,NULL,NULL),
			       ('free','gpu',NULL,1,2,0,0,NULL,NULL),
			       ('free','placeholder','conv-empty',1,2,0,0,NULL,NULL),
			       ('free','content','conv-content',1,2,1,1,NULL,NULL),
			       ('gated','gpu',NULL,1,2,0,0,NULL,NULL),
			       ('gated','byok',NULL,1,2,0,0,NULL,NULL);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,metadata,ready_at,allowance_deadline)
			VALUES ('free','p','parked',1,2,'pending','soniox',NULL,'infinity',now()+interval '6 days'),
			       ('free','d','deadline',1,2,'pending','soniox',NULL,now(),now()+interval '6 days'),
			       ('free','i','infinite',1,2,'pending','soniox',NULL,'infinity',NULL),
			       ('free','r','released',1,2,'pending','soniox',NULL,'infinity',now()+interval '6 days'),
			       ('free','m1','mixed',1,2,'pending','soniox',NULL,'infinity',now()+interval '6 days'),
			       ('free','m2','mixed',1,2,'pending','modulate',NULL,now(),NULL),
			       ('free','x','results',1,2,'pending','soniox',NULL,'infinity',now()+interval '6 days'),
			       ('free','g','gpu',1,2,'pending','gpu',NULL,now(),NULL),
			       ('free','e','placeholder',1,2,'pending','soniox',NULL,'infinity',now()+interval '6 days'),
			       ('free','c','content',1,2,'pending','soniox',NULL,'infinity',now()+interval '6 days'),
			       ('gated','g','gpu',1,2,'pending','gpu',NULL,now(),NULL),
			       ('gated','b','byok',1,2,'pending','gpu','{"funding":"byok"}',now(),NULL);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,
			reservation,reserved_at,lease_until)
			VALUES ('free','v','reserved',1,2,'reserved','soniox','1',now(),now()+interval '1 minute');
	`); err != nil {
		t.Fatal(err)
	}
	check := func(want ...string) {
		t.Helper()
		now := time.Now()
		targets, err := s.PublicationTargets(ctx, now, 100)
		if err != nil {
			t.Fatal(err)
		}
		page, _, err := s.PublicationPage(ctx, now, PublicationCursor{})
		if err != nil {
			t.Fatal(err)
		}
		var replay, worker []string
		for _, r := range targets {
			replay = append(replay, r.UID+"/"+r.ID)
		}
		for _, r := range page {
			worker = append(worker, r.UID+"/"+r.ID)
		}
		slices.Sort(replay)
		slices.Sort(worker)
		slices.Sort(want)
		if !slices.Equal(replay, want) || !slices.Equal(worker, want) {
			t.Fatalf("replay %v, worker %v, want %v", replay, worker, want)
		}
	}
	// Parked-only sessions, by either marker, open nothing; neither does the
	// drain branch retire a placeholder while its parked chunk is outstanding.
	check("free/mixed", "free/results", "free/reserved", "free/gpu", "gated/byok")
	if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET ready_at=now(),allowance_deadline=NULL
		WHERE uid='free' AND chunk_key='r'`); err != nil {
		t.Fatal(err)
	}
	check("free/mixed", "free/results", "free/reserved", "free/gpu", "gated/byok", "free/released")
	// An expired parked chunk fails; the empty placeholder then drains as before.
	if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET state='failed'
		WHERE uid='free' AND chunk_key IN ('e','c')`); err != nil {
		t.Fatal(err)
	}
	check("free/mixed", "free/results", "free/reserved", "free/gpu", "gated/byok", "free/released", "free/placeholder")
}

// Late words clear summary_at on sessions whose last chunk is old. However many wait,
// they must not push new sessions out of the bounded windows.
func TestReopenedNotesDoNotCrowdOutNewSessions(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('owner'),('z');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,last_chunk_at,revision,flushed,summary_retry_at,summary_disposition)
			SELECT 'owner',i::text,i::text,1,2,now()-interval '3 days'+i*interval '1 second',2,2,now()+interval '10 minutes','reopened'
			FROM generate_series(1,600) i;
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,last_chunk_at,revision,dirty_since,last_result_at)
			SELECT 'z','new-'||i,1,2,now()-interval '1 minute',1,now()-interval '1 minute',now()-interval '1 minute' FROM generate_series(1,100) i;
	`); err != nil {
		t.Fatal(err)
	}
	page, _, err := s.PublicationPage(ctx, time.Now(), PublicationCursor{})
	if err != nil {
		t.Fatal(err)
	}
	if len(page) != 100 || slices.ContainsFunc(page, func(row PublicationCandidate) bool { return row.UID != "z" }) {
		t.Fatalf("first page has %d rows, want only the 100 new sessions", len(page))
	}
}

func TestPublicationDirtySweepWrapsPastRefusalsAndTies(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	// Keep every dirty row outside the first few key and intake windows.
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('a'),('b'),('c');
		INSERT INTO session_owner_privacy(uid,revision,generation,refused,deleting,memo_token)
			VALUES ('b',now(),1,true,false,'token');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed)
			SELECT 'a',i::text,i::text,1,2,1,1 FROM generate_series(1,512) i;
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,revision,dirty_since,last_result_at,summary_at)
			SELECT CASE WHEN i<=128 THEN 'b' ELSE 'c' END,i::text,1,2,1,now()-interval '1 hour',
				now()-interval '1 hour'+i*interval '1 second',now() FROM generate_series(1,129) i;
	`); err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	page, first, err := s.PublicationPage(ctx, now, PublicationCursor{})
	if err != nil || len(page) != 0 || first.AfterResult == nil {
		t.Fatalf("refused page returned %d rows, error %v", len(page), err)
	}
	if _, err = s.pool.Exec(ctx, `
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,revision,dirty_since,summary_at)
			VALUES ('c','late',1,2,1,$1,now())`, now.Add(time.Second)); err != nil {
		t.Fatal(err)
	}
	later := now.Add(time.Minute)
	page, second, err := s.PublicationPage(ctx, later, first)
	if err != nil || len(page) != 1 || page[0].ID != "129" || !second.ThroughDirty.IsZero() {
		t.Fatalf("frozen sweep did not end after the tie: %v, %v", page, err)
	}
	_, third, err := s.PublicationPage(ctx, later, second)
	if err != nil || third.AfterDirty != first.AfterDirty {
		t.Fatalf("dirty sweep did not wrap: %v", err)
	}
	page, fourth, err := s.PublicationPage(ctx, later, third)
	if err != nil || len(page) != 2 || page[1].ID != "late" {
		t.Fatalf("next sweep missed a new dirty session: %v, %v", page, err)
	}
	// More than 128 identical pairs cannot be separated by session_flush_due.
	// The key walk must still reach both eligible sessions beyond the tie.
	if _, err = s.pool.Exec(ctx, `UPDATE sessions SET dirty_since=now(),last_result_at=NULL WHERE dirty_since IS NOT NULL`); err != nil {
		t.Fatal(err)
	}
	_, fifth, err := s.PublicationPage(ctx, later, fourth)
	if err != nil || fifth.AfterDirty.IsZero() || fifth.AfterResult != nil {
		t.Fatalf("could not advance past a NULL result: %v", err)
	}
	page, _, err = s.PublicationPage(ctx, later, fifth)
	if err != nil || len(page) != 2 || !page[0].Walk || !page[1].Walk {
		t.Fatalf("key walk missed tied sessions: %v, %v", page, err)
	}
}
