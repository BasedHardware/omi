package sessionstore

import (
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// GPU and vendor polls interleave on one store while fresh foreground and
// late fresh work arrive before every claim. Each route still gives every
// agedTurnEvery-th seed to the next class below fresh foreground work, the
// other turns stay fresh, and an aged turn with no work in its class falls
// back to the fresh-first order.
func TestAgedTurnClaimsEveryLowerClassUnderFreshArrivals(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ('owner')"); err != nil {
		t.Fatal(err)
	}
	routes := []session.Route{session.GPU, session.Soniox}
	insert := func(route session.Route, key string, late, fresh bool) {
		t.Helper()
		age := 0
		if late {
			age = 3600 // captured an hour before receipt
		}
		key = string(route) + "-" + key
		_, err := s.pool.Exec(ctx, `
            WITH s AS (INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s) VALUES ('owner',$1,0,1))
            INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,route,state,received_at,metadata)
            SELECT 'owner',$1,$1,e-1,e,$2,'pending',now(),jsonb_build_object('fresh',$4::bool)
            FROM (SELECT EXTRACT(EPOCH FROM now())::float8-$3 AS e) t`, key, route, age, fresh)
		if err != nil {
			t.Fatal(err)
		}
	}
	// One waiting chunk in each lower class, oldest first.
	for _, route := range routes {
		insert(route, "foreground-backlog", false, false)
		insert(route, "late-backlog", true, false)
	}
	// Expected aged picks per aged-class rotation; the late fresh stream
	// is never empty, and the fourth aged turn finds foreground backlog drained.
	aged := []string{"foreground-backlog", "late-fresh-1", "late-backlog", "fresh"}
	lags := make([]int, len(routes))
	for turn := 1; turn <= len(aged)*agedTurnEvery; turn++ {
		for r, route := range routes {
			insert(route, "fresh-"+strconv.Itoa(turn), false, true)
			insert(route, "late-fresh-"+strconv.Itoa(turn), true, true)
			var leases []Lease
			var err error
			if route == session.GPU {
				leases, err = s.ClaimGPU(ctx, 1, 1, 10, time.Minute, 3)
			} else {
				leases, err = s.Claim(ctx, route, 1, 10, time.Minute)
			}
			want := "fresh-" + strconv.Itoa(turn-lags[r])
			if turn%agedTurnEvery == 0 && aged[turn/agedTurnEvery-1] != "fresh" {
				lags[r]++
				want = aged[turn/agedTurnEvery-1]
			}
			want = string(route) + "-" + want
			if err != nil || len(leases) != 1 || string(leases[0].Chunk.Key) != want {
				t.Fatalf("%s turn %d: want %s, got %+v, %v", route, turn, want, leases, err)
			}
		}
	}
}
