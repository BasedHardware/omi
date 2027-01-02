package sessionstore

import (
	"encoding/json"
	"errors"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type uploadPlanNode struct {
	Cond     string           `json:"Index Cond"`
	Rejected int              `json:"Rows Removed by Join Filter"`
	Loops    int              `json:"Actual Loops"`
	Rows     int              `json:"Actual Rows"`
	Type     string           `json:"Node Type"`
	Relation string           `json:"Relation Name"`
	Index    string           `json:"Index Name"`
	Plans    []uploadPlanNode `json:"Plans"`
}

func (p uploadPlanNode) walk(visit func(uploadPlanNode)) {
	visit(p)
	for _, child := range p.Plans {
		child.walk(visit)
	}
}

// uploadPlans returns the generic plan, which a prepared statement settles on
// after five executions, and the custom plan for args.
func uploadPlans(t *testing.T, s *Store, query string, args ...any) map[string]uploadPlanNode {
	t.Helper()
	plans := map[string]uploadPlanNode{}
	conn, err := s.pool.Acquire(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Release()
	for mode, explain := range map[string]string{"generic": "EXPLAIN (GENERIC_PLAN, FORMAT JSON) ", "custom": "EXPLAIN (FORMAT JSON) "} {
		var raw []byte
		if mode == "generic" {
			// The simple protocol leaves $n unbound, as GENERIC_PLAN requires.
			results, err := conn.Conn().PgConn().Exec(t.Context(), explain+query).ReadAll()
			if err != nil || len(results) != 1 || len(results[0].Rows) != 1 {
				t.Fatalf("%s: %v", mode, err)
			}
			raw = results[0].Rows[0][0]
		} else if err := conn.QueryRow(t.Context(), explain+query, args...).Scan(&raw); err != nil {
			t.Fatalf("%s: %v", mode, err)
		}
		plans[mode] = decodeUploadPlan(t, raw)
	}
	return plans
}

func decodeUploadPlan(t *testing.T, raw []byte) uploadPlanNode {
	t.Helper()
	var result []struct {
		Plan uploadPlanNode `json:"Plan"`
	}
	if err := json.Unmarshal(raw, &result); err != nil || len(result) != 1 {
		t.Fatalf("upload plan: %v %s", err, raw)
	}
	return result[0].Plan
}

// queue_tenants.uid has the database collation and session_chunks.uid has "C".
// A join that compares them in "C" cannot use queue_tenants_pkey.
func checkTenantKey(t *testing.T, name string, plans map[string]uploadPlanNode) {
	t.Helper()
	for mode, plan := range plans {
		plan.walk(func(n uploadPlanNode) {
			if n.Relation == "queue_tenants" && n.Type == "Seq Scan" {
				t.Errorf("%s %s: Seq Scan on queue_tenants", name, mode)
			}
		})
	}
}

// A poll reads its upload's chunks through the upload index, never every chunk
// of the owner. An expired chunk also probes the owner's deletions by key; a
// bitmap index scan names only its index, so that one is allowed by name.
func checkUploadLookup(t *testing.T, name string, plans map[string]uploadPlanNode) {
	t.Helper()
	for mode, plan := range plans {
		lookup := false
		plan.walk(func(n uploadPlanNode) {
			switch {
			case n.Index == "session_upload_lookup":
				lookup = true
			case n.Relation == "session_chunks" && n.Type == "Seq Scan",
				n.Relation == "session_chunks" && n.Index != "",
				n.Index != "" && n.Index != "session_upload_lookup" && n.Index != "session_privacy_purges_pkey" &&
					n.Relation == "" && n.Type == "Bitmap Index Scan":
				t.Errorf("%s %s: %s on session_chunks %s", name, mode, n.Type, n.Index)
			}
		})
		if !lookup {
			t.Errorf("%s %s: no session_upload_lookup scan", name, mode)
		}
	}
}

// One owner holds 3,000 chunks among 2,500 tenants. Upload status polls must
// read only the polled upload's chunks and probe queue_tenants by key.
func TestUploadStatusPlans(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) SELECT 'u'||n FROM generate_series(1,2500) n;
 INSERT INTO sessions(uid,session_id,kind,revision,flushed,conversation_id,capture_start_s,capture_end_s)
 SELECT 'u'||(1+n%2500),'s'||n,'external_upload',1,1,'c'||n,0,20 FROM generate_series(1,5000) n
 UNION ALL SELECT 'u1','p'||n,'external_upload',1,1,'pc'||n,0,20 FROM generate_series(1,1500) n;
 INSERT INTO session_chunks(uid,session_id,chunk_key,kind,capture_start_s,capture_end_s,received_at,route,state,
     upload_ids,upload_details,settled_at)
 SELECT uid,session_id,session_id||'-'||k,'external_upload',k*10,k*10+10,now(),'gpu',
     CASE WHEN session_id LIKE '%0' THEN 'pending' ELSE 'complete' END,
     ARRAY['h'||session_id],jsonb_build_object('h'||session_id,jsonb_build_array(2,'fresh')),
     CASE WHEN session_id NOT LIKE '%0' THEN now() END
 FROM sessions CROSS JOIN generate_series(0,1) k;
 -- Include multi-chunk uploads so ANALYZE sees a distribution of array
 -- elements and a full bitmap of 64 handles is selective on this fixture.
 INSERT INTO session_chunks(uid,chunk_key,capture_start_s,capture_end_s,state,upload_ids)
 SELECT 'u'||(2+n%500),'f'||n,0,1,'silent',ARRAY['f'||(n%500)] FROM generate_series(1,20000) n;
 ANALYZE queue_tenants; ANALYZE sessions; ANALYZE session_chunks;`); err != nil {
		t.Fatal(err)
	}

	// Tenant isolation: another owner never sees the power user's upload.
	for _, poll := range []struct {
		uid   string
		total int
	}{{"u1", 2}, {"u2", 0}} {
		if err := q.Tenant(ctx, poll.uid, func(sc *queue.Scope) error {
			status, err := s.Status(ctx, sc.Admitting(), "hp7")
			if poll.total == 0 && !errors.Is(err, session.ErrAbsent) || poll.total > 0 && (err != nil || status.Total != poll.total || status.Status != "completed") {
				t.Errorf("%s status = %+v, %v", poll.uid, status, err)
			}
			return nil
		}); err != nil {
			t.Fatal(err)
		}
	}
	waited := []Upload{{"u2", "hp7"}, {"u1", "hp7"}, {"u1", "hp7"}, {"u1", "hp10"}, {"u5", "hs4"}, {"u9", "hs4"}, {"u1", "absent"}}
	finished, err := s.Finished(ctx, waited)
	if want := []Upload{{"u1", "hp7"}, {"u5", "hs4"}}; err != nil || !slices.Equal(finished, want) {
		t.Fatalf("finished = %v, %v; want %v", finished, err, want)
	}

	checkFinishedWork(t, s)

	status := uploadPlans(t, s, statusSQL, "u1", "hp7")
	checkUploadLookup(t, "status", status)
	checkTenantKey(t, "status", status)
	checkUploadLookup(t, "deletion", uploadPlans(t, s, uploadBindingSQL, "u1", "hp7"))
	// Exercise the actual batch loop with many owners and both pending and
	// terminal pairs. Every tenth session still has pending chunks.
	var all, want []Upload
	for i := 1; i <= 5000; i++ {
		u := Upload{"u" + strconv.Itoa(1+i%2500), "hs" + strconv.Itoa(i)}
		all = append(all, u)
		if i%10 != 0 {
			want = append(want, u)
		}
	}
	if got, err := s.Finished(ctx, all); err != nil || !slices.Equal(got, want) {
		t.Fatalf("large poll = %d finished, %v; want %d in input order", len(got), err, len(want))
	}
	for name, query := range map[string]string{"heldAudio": heldAudioSQL, "release": releaseHeldSQL, "authorize": authorizeSQL, "recheck": recheckGPUSQL} {
		checkTenantKey(t, name, uploadPlans(t, s, query, tenantArgs(name)...))
	}
	checkTenantKey(t, "park", uploadPlans(t, s, parkSQL, "u1", []string{"hp7-0"}, false, int64(0), 1.0, ""))
	checkTenantKey(t, "claim", uploadPlans(t, s, claimSQL(false, 1, 0), session.GPU, 4, 10.0, int64(60_000_000), 1, 3))
}

func tenantArgs(name string) []any {
	switch name {
	case "authorize":
		return []any{"u1", "hp7-0", "token", true}
	case "heldAudio":
		return []any{"u1"}
	case "release":
		return []any{"u1", false, 10.0, int64(0), PaidReleaseRate, "", nil, nil}
	default:
		return []any{"u1", "hp7-0", "token"}
	}
}

func TestUploadLookupFastUpdateOff(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	var options []string
	if err := s.pool.QueryRow(t.Context(), "SELECT reloptions FROM pg_class WHERE oid='session_upload_lookup'::regclass").Scan(&options); err != nil {
		t.Fatal(err)
	}
	if !slices.Contains(options, "fastupdate=off") {
		t.Fatalf("session_upload_lookup options = %v, want fastupdate=off", options)
	}
}

// Check both ends of a batch under the receipt database's planner settings.
// The generic GIN condition must reference the parameter directly. A derived
// array can still use GIN here but lead to a full scan on a larger table.
func checkFinishedWork(t *testing.T, s *Store) {
	t.Helper()
	cfg := s.pool.Config()
	params := cfg.ConnConfig.RuntimeParams
	params["random_page_cost"] = "4"
	params["effective_cache_size"] = "6552008kB"
	params["max_parallel_workers_per_gather"] = "0"
	params["jit"] = "off"
	pool, err := pgxpool.NewWithConfig(t.Context(), cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	reader := &Store{pool: pool}
	var owners, handles []string
	for i := 1; i <= 64; i++ {
		owners = append(owners, "u1")
		handles = append(handles, "hp"+strconv.Itoa(i))
	}
	for _, size := range []int{1, 64} {
		plans := uploadPlans(t, reader, finishedSQL, owners[:size], handles[:size])
		checkUploadLookup(t, "finished", plans)
		checkTenantKey(t, "finished", plans)
		for mode, plan := range plans {
			plan.walk(func(n uploadPlanNode) {
				if n.Relation == "sessions" && n.Type == "Seq Scan" {
					t.Errorf("%d handles %s: Seq Scan on sessions", size, mode)
				}
				if mode == "generic" && n.Index == "session_upload_lookup" && !strings.Contains(n.Cond, "&& $2") {
					t.Errorf("indirect GIN condition: %s", n.Cond)
				}
			})
		}
	}
	// Counting actual loops catches a separate bitmap per handle. Each
	// session has two equal chunk states that should collapse to one row.
	var raw []byte
	if err := pool.QueryRow(t.Context(), "EXPLAIN (ANALYZE, TIMING OFF, FORMAT JSON) "+finishedSQL,
		owners, handles).Scan(&raw); err != nil {
		t.Fatal(err)
	}
	plan := decodeUploadPlan(t, raw)
	lookups, rejected := 0, 0
	plan.walk(func(n uploadPlanNode) {
		rejected += n.Rejected * n.Loops
		if n.Type == "Bitmap Index Scan" && n.Index == "session_upload_lookup" {
			lookups += n.Loops
		}
		if n.Relation == "sessions" && n.Loops > 64 {
			t.Errorf("64 distinct states: %d probes on sessions", n.Loops)
		}
	})
	if rejected > 128 {
		t.Errorf("128 chunks: rejected %d rows by join filters", rejected)
	}
	if lookups != 1 || plan.Rows != 64 {
		t.Errorf("64 handles: got %d GIN scans and %d state rows, want 1 and 64", lookups, plan.Rows)
	}
}
