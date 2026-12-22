package sessionprivacy

import (
	"slices"
	"strings"
	"testing"
	"time"
)

func TestPublicationPageMatchesReplayEligibility(t *testing.T) {
	if !strings.Contains(publicationRebindSchema, publicationEligibility) {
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

func TestPublicationRebindMigrationRollback(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if err := s.Ready(ctx); err != nil {
		t.Fatal(err)
	}
	for _, old := range []string{publicationParkedSchema, purgeSchema} {
		if _, err := s.pool.Exec(ctx, old); err != nil {
			t.Fatal(err)
		}
		if err := s.Ready(ctx); err == nil || !strings.Contains(err.Error(), "publication fence") {
			t.Fatalf("accepted rollback without the rebind fence: %v", err)
		}
		if err := s.Migrate(ctx); err != nil {
			t.Fatal(err)
		}
		if err := s.Ready(ctx); err != nil {
			t.Fatal(err)
		}
	}
}

func TestStandalonePurgeOnlyAliasesUnacknowledgedExternalMove(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,live,
		    kind,revision,flushed,dirty_since,first_flush_started_at)
		VALUES ('owner','published','a',1,2,true,'external_upload',2,1,now(),now()),
		       ('owner','native','b',1,2,true,'native_record',1,0,now(),now()),
		       ('owner','unattempted','c',1,2,true,'external_upload',1,0,now(),NULL),
		       ('owner','other','d',1,2,false,'external_upload',1,0,now(),now());
		INSERT INTO session_privacy_purges(uid,conversation_id) SELECT uid,session_id FROM sessions`); err != nil {
		t.Fatal(err)
	}
	now := time.Now().Add(time.Hour)
	if page, _, err := s.PublicationPage(ctx, now, PublicationCursor{}); err != nil || len(page) != 4 {
		t.Fatalf("worker returned %d: %v", len(page), err)
	}
	targets, err := s.PublicationTargets(ctx, now, 10)
	if err != nil || len(targets) != 4 {
		t.Fatalf("replay returned %d: %v", len(targets), err)
	}
	for _, target := range targets {
		if refused, err := s.PublicationRefused(ctx, target.UID, target.ID); err != nil || refused {
			t.Fatalf("refused %s: %v", target.ID, err)
		}
	}
	for range 8 {
		if worked, err := s.Purge(ctx, nil, nil); err != nil || !worked {
			t.Fatalf("purge: %t %v", worked, err)
		}
	}
	if kept, err := s.PublicationTargets(ctx, now, 10); err != nil || len(kept) != 4 {
		t.Fatalf("unrelated sessions lost: %v %v", kept, err)
	}
}
