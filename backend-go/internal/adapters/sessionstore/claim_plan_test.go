package sessionstore

import (
	"regexp"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// The oldest chunks are ineligible or ambient. A small work_mem makes a
// backlog-wide sort visible even with only 10k runnable rows.
func TestClaimPlan(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	ctx := t.Context()
	_, err := s.pool.Exec(ctx, `
        INSERT INTO queue_tenants(uid) VALUES ('owner');
        INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s)
        SELECT 'owner',n::text,100,101 FROM generate_series(1,10000) n;
        INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,
            route,state,received_at,metadata,ready_at,allowance_deadline)
        SELECT 'owner',n::text,k||n,100,101,'gpu',
            CASE WHEN k IN ('complete','failed') THEN k ELSE 'pending' END,
            to_timestamp(2000+n), '{}',
            CASE k WHEN 'parked' THEN 'infinity'::timestamptz WHEN 'future' THEN now()+interval '1 day' ELSE now() END,
            CASE WHEN k='unfunded' THEN now()+interval '1 day' END
        FROM generate_series(1,10000) n CROSS JOIN
            unnest(ARRAY['parked','unfunded','complete','failed','future','ambient']) k;
        INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,
            route,state,received_at,metadata) VALUES
            ('owner','1','ambient-fresh',100,101,'gpu','pending',to_timestamp(13000),'{"fresh":true}'),
            ('owner','2','foreground',14000,14001,'gpu','pending',to_timestamp(14002),'{}'),
            ('owner','3','foreground-fresh',15000,15001,'gpu','pending',to_timestamp(15002),'{"fresh":true}');
        ANALYZE session_chunks;
        ANALYZE sessions;
        ANALYZE queue_tenants;`)
	if err != nil {
		t.Fatal(err)
	}

	for _, legacy := range []bool{false, true} {
		for _, slots := range []int{1, 0} {
			checkClaimPlan(t, s, legacy, slots, 0)
		}
	}
	// The aged turn runs only with backfill slots and the idle-only order.
	for aged := 1; aged <= agedClassCount; aged++ {
		checkClaimPlan(t, s, false, 1, aged)
	}
	// Two ambient chunks now share a session. Only one backfill slot
	// is available, even though the worker has room for four chunks.
	if _, err := s.pool.Exec(ctx, "UPDATE session_chunks SET session_id='1' WHERE chunk_key='ambient2'"); err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{"foreground-fresh", "foreground", "ambient-fresh", "ambient1", "ambient2"} {
		if want == "foreground" {
			if got, err := s.ClaimGPU(ctx, 4, 0, 10, time.Minute, 3); err != nil || len(got) != 0 {
				t.Fatalf("no backfill slots: %+v, %v", got, err)
			}
		}
		got, err := s.ClaimGPU(ctx, 4, 1, 10, time.Minute, 3)
		if err != nil || len(got) != 1 || string(got[0].Chunk.Key) != want {
			t.Fatalf("want %s, got %+v, %v", want, got, err)
		}
	}
}

func checkClaimPlan(t *testing.T, s *Store, legacy bool, slots int, aged int) {
	t.Helper()
	ctx := t.Context()
	tx, beginErr := s.pool.Begin(ctx)
	if beginErr != nil {
		t.Fatal(beginErr)
	}
	defer func() {
		if err := tx.Rollback(ctx); err != nil {
			t.Error(err)
		}
	}()
	if _, err := tx.Exec(ctx, "SET LOCAL work_mem='1MB'"); err != nil {
		t.Fatal(err)
	}
	query := claimSQL(legacy, slots, aged)
	rows, err := tx.Query(ctx, "EXPLAIN (ANALYZE, BUFFERS) "+query,
		session.GPU, 4, 10.0, time.Minute.Microseconds(), slots, 3)
	if err != nil {
		t.Fatal(err)
	}
	checkClaimScans(t, rows, legacy, aged > 0)
	// Exercise the cached plan used by long-lived worker connections.
	if _, err = tx.Exec(ctx, "SET LOCAL plan_cache_mode=force_generic_plan; PREPARE poll AS "+query); err != nil {
		t.Fatal(err)
	}
	rows, err = tx.Query(ctx, "EXPLAIN (ANALYZE, BUFFERS) EXECUTE poll('gpu',4,10,60000000,"+strconv.Itoa(slots)+",3)")
	if err != nil {
		t.Fatal(err)
	}
	checkClaimScans(t, rows, legacy, aged > 0)
	if _, err := tx.Exec(ctx, "DEALLOCATE poll"); err != nil {
		t.Fatal(err)
	}
}

func checkClaimScans(t *testing.T, rows pgx.Rows, legacy, aged bool) {
	t.Helper()
	lines, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		t.Fatal(err)
	}
	plan := strings.Join(lines, "\n")
	t.Log(plan)
	if strings.Contains(plan, "Sort Method: external") || strings.Contains(plan, "temp ") || strings.Contains(plan, "Seq Scan on session_chunks") {
		t.Error("claim scanned or spilled the backlog")
	}
	// An aged seed must seek its class, not filter past higher classes.
	if aged && regexp.MustCompile(`Rows Removed by Filter: \d{4,}`).MatchString(plan) {
		t.Error("aged claim filtered past the higher classes")
	}
	priority := "session_claim_priority"
	if legacy {
		priority = "session_claim_lane"
	}
	for _, index := range []string{priority, "session_claim_attempts", "session_unfunded_expiry", "session_compute_reclaim"} {
		if !strings.Contains(plan, index) {
			t.Errorf("missing %s", index)
		}
	}
}

// A route poll must expire exhausted retries even while delayed, but leave
// parked work and authorized leases to their respective owners.
func TestClaimExpiryAndRecovery(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	ctx := t.Context()
	_, err := s.pool.Exec(ctx, `
        INSERT INTO queue_tenants(uid) VALUES ('owner');
        INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s) VALUES ('owner','s',100,101);
        INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,
            route,state,attempts,ready_at,allowance_deadline,lease_until)
        SELECT 'owner','s',k,100,101,'gpu',CASE WHEN k IN ('spent','retry') THEN 'reserved' ELSE 'pending' END,
            CASE WHEN k='retry' THEN 1 ELSE 2 END,
            CASE WHEN k IN ('parked','due','held') THEN 'infinity'::timestamptz
                WHEN k='delayed' THEN now()+interval '1 day' ELSE now() END,
            CASE WHEN k='due' THEN now() WHEN k='held' THEN now()+interval '1 day' END,
            CASE WHEN k IN ('spent','retry') THEN now() END
        FROM unnest(ARRAY['spent','retry','parked','due','held','delayed']) k;`)
	if err != nil {
		t.Fatal(err)
	}
	leases, err := s.ClaimGPU(ctx, 4, 1, 10, time.Minute, 2)
	if err != nil || len(leases) != 1 || leases[0].Chunk.Key != "retry" || leases[0].Attempt != 2 {
		t.Fatalf("reclaim = %+v, %v", leases, err)
	}
	var failed, pending []string
	err = s.pool.QueryRow(ctx, `SELECT array_agg(chunk_key ORDER BY chunk_key) FILTER (WHERE state='failed'),
        array_agg(chunk_key ORDER BY chunk_key) FILTER (WHERE state='pending') FROM session_chunks`).Scan(&failed, &pending)
	if err != nil || strings.Join(failed, ",") != "delayed,due,spent" || strings.Join(pending, ",") != "held,parked" {
		t.Fatalf("failed=%v pending=%v err=%v", failed, pending, err)
	}
}

func TestForegroundUnits(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	ctx := t.Context()
	check := func(want int) {
		t.Helper()
		if got, err := s.ForegroundUnits(ctx, 2); err != nil || got != want {
			t.Fatalf("foreground = %d, %v, want %d", got, err, want)
		}
	}
	check(0)
	_, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid,entitlement_check_at)
 SELECT u,CASE WHEN u='held' THEN now() END FROM unnest(ARRAY['ok','held','refused','deleted']) u;
 INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,deleted_at)
 SELECT uid,'s',0,4000,CASE WHEN uid='deleted' THEN now() END FROM queue_tenants;
 INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting)
 VALUES ('refused',now(),1,'',true,false);
 INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,route,state,
 received_at,metadata,attempts,lease_until,ready_at,allowance_deadline)
 SELECT uid,'s',k,0,CASE WHEN k='long' THEN 3601 ELSE 3600 END,
 CASE WHEN k='vendor' THEN 'soniox' ELSE 'gpu' END,
 CASE WHEN k IN ('live','expired') THEN 'reserved' ELSE 'pending' END,
 to_timestamp(CASE WHEN k='ambient' THEN 4501 ELSE 4500 END),
 jsonb_build_object('fresh',k<>'recent','untrusted_capture',k='untrusted',
 'funding',CASE WHEN k='byok' THEN 'byok' END),
 CASE WHEN k='spent' THEN 2 ELSE 1 END,
 CASE WHEN k='live' THEN now()+interval '1 day' WHEN k='expired' THEN now() END,
 CASE WHEN k='later' THEN now()+interval '1 day' WHEN k='parked' THEN 'infinity' ELSE now() END,
 CASE WHEN k='allowance' THEN now()+interval '1 day' END
 FROM queue_tenants CROSS JOIN unnest(ARRAY['fresh','recent','expired','live','spent','vendor','ambient',
 'untrusted','long','later','parked','allowance','byok']) k WHERE k<>'byok' OR uid='held';`)
	if err != nil {
		t.Fatal(err)
	}
	check(4) // fresh, recent, expired and held owner's BYOK
	_, err = s.pool.Exec(ctx, `
 INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,route,state,received_at,metadata)
 SELECT 'ok','s',n,0,1,'gpu','pending',to_timestamp(CASE WHEN n<=10000 THEN 2 ELSE 9999 END),'{}'
 FROM generate_series(1,50000) n;
 ANALYZE session_chunks`)
	if err != nil {
		t.Fatal(err)
	}
	checkForegroundScan(t, s)
	check(1024)
	if _, err := s.pool.Exec(ctx, "UPDATE session_chunks SET attempts=2 WHERE uid='ok'"); err != nil {
		t.Fatal(err)
	}
	if _, err := s.ForegroundUnits(ctx, 2); err == nil {
		t.Fatal("incomplete prefix published")
	}
}

func checkForegroundScan(t *testing.T, s *Store) {
	t.Helper()
	ctx := t.Context()
	planErr := pgx.BeginTxFunc(ctx, s.pool, pgx.TxOptions{}, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, foregroundSettings); err != nil {
			return err
		}
		if err := checkForegroundPlan(ctx, tx); err != nil {
			return err
		}
		rows, err := tx.Query(ctx, "EXPLAIN (ANALYZE, BUFFERS) EXECUTE "+foregroundPlan+"('gpu',1024,3600,0,0,2)")
		if err != nil {
			return err
		}
		lines, err := pgx.CollectRows(rows, pgx.RowTo[string])
		plan := strings.Join(lines, "\n")
		t.Log(plan)
		if strings.Contains(plan, "Seq Scan") || strings.Contains(plan, "Sort ") || !strings.Contains(plan, "rows=4097 loops=1") {
			t.Error("expected bounded foreground index scan")
		}
		return err
	})
	if planErr != nil {
		t.Fatal(planErr)
	}
}
