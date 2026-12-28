package sessionstore

import (
	"context"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// ParkedAges counts one route's parked chunks by time since parking, which is six days before
// the deadline stamped on the chunk (parkDeadline).
type ParkedAges struct {
	Under1d, From1dTo3d, From3dTo6d int64
}

// Parked is a fleet-wide count of chunks parked for allowance or funding, without owner
// identifiers. The counts are lower bounds when Truncated.
type Parked struct {
	Routes    map[session.Route]ParkedAges
	People    int64
	Truncated bool
}

// parkedScan caps the rows one sample reads.
const parkedScan = 500000

// A range read of session_unfunded_expiry with no joins, so chunks of deleted sessions and refused
// owners count until they fail. Owners are grouped first, which keeps the distinct count small.
// The last row, with a null route, is the total. $1 is the sample time, $2 the row cap.
const parkedSQL = `WITH parked AS (
 SELECT uid,route,allowance_deadline-$1::timestamptz AS remaining FROM session_chunks
 WHERE state='pending' AND allowance_deadline>$1::timestamptz AND route IS NOT NULL LIMIT $2
 ), owners AS (
 SELECT uid,route,count(*) FILTER (WHERE remaining>interval '5 days') AS under_1d,
 count(*) FILTER (WHERE remaining<=interval '5 days' AND remaining>interval '3 days') AS from_1d,
 count(*) FILTER (WHERE remaining<=interval '3 days') AS from_3d
 FROM parked GROUP BY uid,route)
 SELECT route,COALESCE(sum(under_1d),0)::bigint,COALESCE(sum(from_1d),0)::bigint,COALESCE(sum(from_3d),0)::bigint,count(DISTINCT uid)
 FROM owners GROUP BY GROUPING SETS ((route),())`

// ParkedSample counts parked chunks by route and age, and the people who own them.
func (s *Store) ParkedSample(ctx context.Context, now time.Time) (Parked, error) {
	return s.parkedSample(ctx, now, parkedScan)
}

func (s *Store) parkedSample(ctx context.Context, now time.Time, scan int64) (Parked, error) {
	out := Parked{Routes: make(map[session.Route]ParkedAges)}
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		// The planner prices a scan of the whole table close to this range, so rule it out.
		if _, err := tx.Exec(ctx, "SET LOCAL statement_timeout='10s'; SET LOCAL enable_seqscan=off"); err != nil {
			return err
		}
		rows, err := tx.Query(ctx, parkedSQL, now, scan+1)
		if err != nil {
			return err
		}
		var route *session.Route
		var ages ParkedAges
		var people int64
		_, err = pgx.ForEachRow(rows, []any{&route, &ages.Under1d, &ages.From1dTo3d, &ages.From3dTo6d, &people}, func() error {
			if route != nil {
				out.Routes[*route] = ages
				return nil
			}
			out.People = people
			out.Truncated = ages.Under1d+ages.From1dTo3d+ages.From3dTo6d > scan
			return nil
		})
		return err
	})
	if err != nil {
		return Parked{}, err
	}
	return out, nil
}
