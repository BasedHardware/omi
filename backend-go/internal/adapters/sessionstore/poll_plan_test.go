package sessionstore

import (
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

// Four chunks per session, five sessions per owner. The session number's
// last digit selects pending (0-2), reserved (3) or settled (4-9). Arrival
// lag varies independently of the fresh flag within each batch.
func TestSessionPollPlans(t *testing.T) {
	s, _ := testStore(t)
	ctx := t.Context()
	// Include the privacy indexes and the actual publication function.
	files, globErr := filepath.Glob("../sessionprivacy/migrations/*.sql")
	if globErr != nil {
		t.Fatal(globErr)
	}
	for _, file := range files {
		raw, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := s.pool.Exec(ctx, string(raw)); err != nil {
			t.Fatal(err)
		}
	}
	_, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) SELECT n FROM generate_series(1,2500) n;
 INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting)
 SELECT uid,now(),1,uid,uid::int%101=0,false FROM queue_tenants;
 INSERT INTO session_privacy_purges(uid,conversation_id,finished_at)
 SELECT uid,'removed',now() FROM queue_tenants WHERE uid::int%5=0;
 ANALYZE session_owner_privacy; ANALYZE session_privacy_purges;
 INSERT INTO sessions(uid,session_id,kind,finish,conversation_id,capture_start_s,capture_end_s,
     last_chunk_at,revision,flushed,dirty_since,last_result_at,summary_at)
 SELECT 1+n%2500,n,'native_record',CASE WHEN n%20=5 THEN '{}'::jsonb END,
     CASE WHEN n%10<>0 THEN n END,100,140,now()-interval '1 hour'-n*interval '1 second',
     CASE WHEN n%10<3 THEN 0 ELSE 1 END,CASE WHEN n%10<4 THEN 0 ELSE 1 END,
     CASE WHEN n%10=3 THEN now()-interval '1 hour' END,
     CASE WHEN n%10>=3 THEN now()-interval '1 hour' END,
     CASE WHEN n%10>=6 THEN now() END
 FROM generate_series(1,12500) n;
 INSERT INTO session_chunks(uid,session_id,chunk_key,kind,capture_start_s,capture_end_s,
     object_uri,object_generation,received_at,metadata,route,state,reservation,reserved_at,lease_until,authorized_at,result,settled_at)
 SELECT 1+n%2500,n,n||'-'||k,'native_record',100+k*10,110+k*10,
     'gs://fixture/audio',1,to_timestamp(110+k*10+CASE WHEN n%3=0 THEN 3600 ELSE 0 END),
     jsonb_build_object('fresh',k%2=0),CASE WHEN n%7=0 THEN 'soniox' ELSE 'gpu' END,
     CASE WHEN n%10<3 THEN 'pending' WHEN n%10=3 THEN 'reserved' ELSE 'complete' END,
     CASE WHEN n%10=3 THEN '1' END,CASE WHEN n%10=3 THEN now()-interval '1 minute' END,
     CASE WHEN n%10=3 THEN now()+(k-1)*interval '1 minute' END,
     CASE WHEN n%10=3 AND n%7=0 THEN now() END,
     CASE WHEN n%10=3 AND n%7=0 AND k=0 THEN '{}'::jsonb END,
     CASE WHEN n%10>=4 THEN now() END
 FROM generate_series(1,12500) n CROSS JOIN generate_series(0,3) k;
 UPDATE sessions SET target_conversation_id=session_id;
 INSERT INTO session_record_retention(uid,conversation_id,blocked) SELECT uid,session_id,false FROM sessions;
 ANALYZE session_record_retention;
 ANALYZE session_chunks; ANALYZE sessions; ANALYZE queue_tenants;`)
	if err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	pgtest.CheckPlan(t, s.pool, "claim", claimSQL(false, 1, 0), session.GPU, 4, 10.0, time.Minute.Microseconds(), 1, 3)
	pgtest.CheckPlan(t, s.pool, "freshOnly", claimSQL(false, 0, 0), session.GPU, 4, 10.0, time.Minute.Microseconds(), 0, 3)
	pgtest.CheckPlan(t, s.pool, "lane", claimSQL(true, 1, 0), session.GPU, 4, 10.0, time.Minute.Microseconds(), 1, 3)
	for aged := 1; aged <= agedClassCount; aged++ {
		pgtest.CheckPlan(t, s.pool, "aged"+strconv.Itoa(aged), claimSQL(false, 1, aged), session.GPU, 4, 10.0, time.Minute.Microseconds(), 1, 3)
	}
	pgtest.CheckPlan(t, s.pool, "vendor", claimSQL(false, 1, 0), session.Soniox, 1, 10.0, time.Minute.Microseconds(), 1, 3)
	pgtest.CheckPlan(t, s.pool, "agedVendor", claimSQL(false, 1, agedClassCount), session.Soniox, 1, 10.0, time.Minute.Microseconds(), 1, 3)
	pgtest.CheckPlan(t, s.pool, "routeDepth", routeDepthSQL, 5, DefaultMaxAttempts, cohereAttempts)
	pgtest.CheckPlan(t, s.pool, "receipt", replayReceiptSQL, session.Soniox)
	pgtest.CheckPlan(t, s.pool, "recovery", replayReceiptSQL, "")
	// Session 63 has an authorized Soniox reservation for owner 64.
	pgtest.CheckPlan(t, s.pool, "settle", settleSQL, "64", "63-0", "1", session.Complete, []byte("{}"), 1.0, true, false, "", false, false)
	for _, tc := range []struct {
		name, sql string
		args      []any
	}{
		{"due", dueErrors, nil}, {"budget", budgetSQL, []any{10.0, secondErrorLimit}},
		{"read", recoveryPiece, []any{"64", "63-0", true}}, {"reopen", recoverSQL, []any{"64", "63-0", true, int64(7), "gs://fixture/audio"}},
		{"send", checkFinalSQL, []any{"64", "63-0"}},
	} {
		for mode, plan := range uploadPlans(t, s, tc.sql, tc.args...) {
			var nodes []string
			plan.walk(func(n uploadPlanNode) {
				if n.Index != "" {
					nodes = append(nodes, n.Index)
				} else if n.Relation != "" {
					nodes = append(nodes, n.Type+" "+n.Relation)
				}
				if n.Type == "Seq Scan" && (n.Relation == "session_chunks" || n.Relation == "sessions" || n.Relation == "queue_tenants") {
					t.Errorf("%s %s full scan of %s", tc.name, mode, n.Relation)
				}
			})
			t.Logf("second error %s %s: %s", tc.name, mode, strings.Join(nodes, ", "))
			if tc.name == "due" && !strings.Contains(strings.Join(nodes, " "), "session_second_error_due") {
				t.Fatal("missing due index")
			}
		}
	}
	pgtest.CheckPlan(t, s.pool, "expiry", expireAuthorizedSQL, DefaultMaxAttempts, true, true)
	pgtest.CheckPlan(t, s.pool, "cohereSweep", sweepCohereSQL, false, CohereMaxWait.Microseconds(), cohereSweep)
	pgtest.CheckPlan(t, s.pool, "cohereState", cohereStateSQL, coherePullFresh.Microseconds(), cohereBacklog.Microseconds())
	pgtest.CheckPlan(t, s.pool, "promotion", promotionTargetsSQL, 32)
	pgtest.CheckPlan(t, s.pool, "summary", summaryTargetsSQL, now.Add(-rules.SummaryIdle), now, 32)
	pgtest.CheckPlan(t, s.pool, "publication", publicationTargetsSQL, now, 32)

	t.Run("summaryRetryRange", func(t *testing.T) {
		// Exercise both active and old retries. A full walk of the partial
		// index passes a simple no-sequential-scan check.
		_, err := s.pool.Exec(t.Context(), `UPDATE sessions SET summary_retry_at=
			CASE WHEN session_id::int <= 100 THEN now() ELSE now()-interval '1 day' END
			WHERE revision=flushed AND revision>0 AND summary_at IS NULL;
			ANALYZE sessions`)
		if err != nil {
			t.Fatal(err)
		}
		rows, err := s.pool.Query(t.Context(), "EXPLAIN (ANALYZE, BUFFERS) "+summaryRetrySessionsSQL)
		if err != nil {
			t.Fatal(err)
		}
		lines, err := pgx.CollectRows(rows, pgx.RowTo[string])
		if err != nil {
			t.Fatal(err)
		}
		t.Log(strings.Join(lines, "\n"))
		for _, line := range lines {
			if strings.Contains(line, "Index Cond:") && strings.Count(line, "COALESCE") >= 2 &&
				strings.Contains(line, ">=") && strings.Contains(line, "<=") {
				return
			}
		}
		t.Fatal("summary retry count needs lower and upper index bounds")
	})

	// Production shape: the oldest pending chunks are parked. The age probe must not walk them.
	_, err = s.pool.Exec(ctx, `UPDATE session_chunks SET allowance_deadline=now()+interval '6 days'
 WHERE state='pending' AND received_at<to_timestamp(3000); ANALYZE session_chunks`)
	if err != nil {
		t.Fatal(err)
	}
	rows, err := s.pool.Query(ctx, "EXPLAIN "+routeDepthSQL, 5, DefaultMaxAttempts, cohereAttempts)
	if err != nil {
		t.Fatal(err)
	}
	plan, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		t.Fatal(err)
	}
	if text := strings.Join(plan, "\n"); !strings.Contains(text, "session_claim_lane") || strings.Contains(text, "session_unprocessed_age") {
		t.Fatalf("the age probe must read the claim lane:\n%s", text)
	}
}
