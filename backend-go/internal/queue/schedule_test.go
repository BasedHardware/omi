package queue

import (
	"fmt"
	"math/rand/v2"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

func TestScheduledTurns(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	rng := rand.New(rand.NewPCG(3100, 49))
	type item struct {
		key     string
		seconds int
		ordered bool
	}
	type owner struct {
		turn   int
		paused bool
		jobs   []item
	}
	var owners [12]owner
	for step := 1; step <= 250; step++ {
		i := rng.IntN(len(owners))
		u := &owners[i]
		if step%3 == 0 {
			u.paused = !u.paused
		}
		id := fmt.Sprintf("%02d", i)
		key := fmt.Sprint(step)
		secs := 1 + rng.IntN(4)
		n := demo(key, id)
		n.AudioDuration = time.Duration(secs) * time.Second
		n.RunAt = time.Unix(int64(step), 0)
		ordered := rng.IntN(2) == 1
		if ordered {
			n = inLane(n, "stream", n.RunAt)
		}
		enqueue(t, ctx, s, n)
		u.jobs = append(u.jobs, item{key, secs, ordered})
		if _, err := s.pool.Exec(ctx, `UPDATE queue_tenants SET check_after=CASE WHEN $2 THEN 'infinity'::timestamptz ELSE '-infinity' END WHERE uid=$1`, id, u.paused); err != nil {
			t.Fatal(err)
		}
		ceiling := rng.IntN(5)
		first, pos := -1, 0
		for j, o := range owners {
			if o.paused || first >= 0 && o.turn >= owners[first].turn {
				continue
			}
			seenHead := false
			for k, work := range o.jobs {
				if work.ordered && seenHead {
					continue
				}
				seenHead = seenHead || work.ordered
				if ceiling == 0 || work.seconds <= ceiling {
					first, pos = j, k
					break
				}
			}
		}
		got, err := s.LeaseExternalWithOptions(ctx, []string{kindDemo}, 1, ExternalLeaseOptions{MaxAudioSeconds: float64(ceiling)})
		if err != nil {
			t.Fatal(err)
		}
		if first < 0 {
			if len(got) != 0 {
				t.Fatalf("step %d: expected no work, got %v", step, got)
			}
			continue
		}
		chosen := &owners[first]
		want := chosen.jobs[pos].key
		if len(got) != 1 || got[0].Key != want {
			t.Fatalf("step %d: want %s, got %v", step, want, got)
		}
		chosen.turn = step
		chosen.jobs = append(chosen.jobs[:pos], chosen.jobs[pos+1:]...)
		if _, err := s.pool.Exec(ctx, `UPDATE queue_jobs SET state='completed',outcome='success',ready_at=NULL,lease_until=NULL,lane_head=false WHERE job_key=$1`, want); err != nil {
			t.Fatal(err)
		}
	}
}

func TestScheduleLastCompletionAndRedrive(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	enqueue(t, ctx, s, demo("job", "owner"))
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, lockErr := tx.Exec(ctx, "SELECT uid FROM queue_tenants WHERE uid='owner' FOR NO KEY UPDATE"); lockErr != nil {
			return lockErr
		}
		_, parkErr := s.pool.Exec(ctx, `UPDATE queue_jobs SET state='parked', outcome='failure',ready_at=NULL WHERE job_key='job'`)
		return parkErr
	})
	if err != nil {
		t.Fatal(err)
	}
	var active bool
	check := func(want bool) {
		t.Helper()
		if err = s.pool.QueryRow(ctx, "SELECT scheduled IS NOT FALSE FROM queue_tenants WHERE uid='owner'").Scan(&active); err != nil || active != want {
			t.Fatalf("scheduled %v, want %v: %v", active, want, err)
		}
	}
	check(true)
	enqueue(t, ctx, s, demo("next", "owner"))
	apply(t, claim(t, ctx, s), Done())
	check(false)
	enqueue(t, ctx, s, demo("next", "owner"))
	check(false)
	if err = s.Redrive(ctx, "job"); err != nil {
		t.Fatal(err)
	}
	check(true)
	apply(t, claim(t, ctx, s), Done())
	check(false)
	enqueue(t, ctx, s, demo("later", "owner"))
	check(true)
}
