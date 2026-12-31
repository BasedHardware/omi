package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// CohereFallback is why a chunk left the Cohere GPU lane for the vendor Python chose.
type CohereFallback string

const (
	// CohereWorkerFailed is a failure the worker reported.
	CohereWorkerFailed CohereFallback = "worker_failure"
	// CohereReleased is granted work the worker gave back.
	CohereReleased CohereFallback = "released"
	// CohereEmpty is speech that the model answered without words.
	CohereEmpty CohereFallback = "empty"
	// CohereLeaseExpired is granted work whose worker never reported.
	CohereLeaseExpired CohereFallback = "lease_expired"
	// CohereWaited is a chunk that no worker took within CohereMaxWait.
	CohereWaited CohereFallback = "queue_wait"
	// CohereOff is a chunk still queued when the lane was switched off.
	CohereOff CohereFallback = "lane_off"
)

const (
	// CohereMaxWait bounds the time from intake to a grant, whatever the worker does with the lease.
	CohereMaxWait = 5 * time.Minute
	// cohereBacklog closes admission before queued work reaches CohereMaxWait.
	cohereBacklog = CohereMaxWait / 2
	// coherePullFresh is how recently a worker must have asked for work, unless one holds a lease.
	coherePullFresh = 2 * time.Minute
	// cohereBreaker consecutive failures close admission for coherePause.
	cohereBreaker = 5
	coherePause   = 5 * time.Minute
	cohereSweep   = 500
	// cohereAttempts keeps a claim from failing a chunk: only the fallback ends its time here.
	cohereAttempts = 1 << 30
)

// The first send at the vendor keeps every rule it has without the Cohere lane: vendor_spans
// stay on the row and the vendor's attempts start at zero.
const leaveCohere = `state='pending',route=COALESCE(c.metadata->>'cohere_fallback','modulate'),attempts=0,
		reservation=NULL,reserved_at=NULL,lease_until=NULL,authorized_at=NULL,metadata=c.metadata-'cohere_fallback'`

// CohereInstalled keeps the lane closed until its manual migration is installed.
func (s *Store) CohereInstalled(ctx context.Context) bool {
	var ok bool
	return s.pool.QueryRow(ctx, `SELECT to_regclass('cohere_lane') IS NOT NULL
 AND EXISTS(SELECT FROM schema_sessionstore WHERE name='031_cohere_route.sql')`).Scan(&ok) == nil && ok
}

// ClaimCohere leases chunks of the Cohere lane only. ClaimGPU never returns them.
func (s *Store) ClaimCohere(ctx context.Context, limit, backfill int, maxSeconds float64, lease time.Duration) ([]Lease, error) {
	return s.claim(ctx, session.Cohere, limit, backfill, maxSeconds, lease, cohereAttempts)
}

// CoherePulled records that a Cohere worker is asking for work.
func (s *Store) CoherePulled(ctx context.Context) error {
	_, err := s.pool.Exec(ctx, "UPDATE cohere_lane SET pulled_at=statement_timestamp()")
	return err
}

const cohereStateSQL = `SELECT CASE
	WHEN l.closed_until>statement_timestamp() THEN 'breaker'
	WHEN l.pulled_at<=statement_timestamp()-$1::bigint*interval '1 microsecond' AND NOT EXISTS (
		SELECT FROM session_chunks c WHERE c.route='cohere' AND c.state='reserved' AND c.lease_until>statement_timestamp()) THEN 'unhealthy'
	WHEN EXISTS (SELECT FROM session_chunks c WHERE c.route='cohere' AND c.state='pending'
		AND c.received_at<=statement_timestamp()-$2::bigint*interval '1 microsecond'
		AND c.allowance_deadline IS NULL AND c.ready_at<'infinity') THEN 'backlog'
	ELSE 'open' END FROM cohere_lane l`

// CohereState says whether the lane takes new work: open, unhealthy, breaker or backlog.
func (s *Store) CohereState(ctx context.Context) (string, error) {
	var state string
	err := s.pool.QueryRow(ctx, cohereStateSQL, coherePullFresh.Microseconds(), cohereBacklog.Microseconds()).Scan(&state)
	return state, err
}

const fallbackCohereSQL = `UPDATE session_chunks c SET ` + leaveCohere + `,ready_at=statement_timestamp()
		WHERE c.uid=$1 AND c.chunk_key=$2 AND c.reservation=$3 AND c.route='cohere' AND c.state='reserved' AND c.result IS NULL
		RETURNING c.route,c.capture_end_s-c.capture_start_s`

// FallbackCohere gives a reserved Cohere chunk to its vendor. The reservation is the fence: a lease
// that ran out but was not swept yet still moves. False means the chunk is not this worker's Cohere work.
func (s *Store) FallbackCohere(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, reason CohereFallback) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	var vendor session.Route
	var seconds float64
	err := s.pool.QueryRow(ctx, fallbackCohereSQL, a.Tenant(), key, token).Scan(&vendor, &seconds)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	s.observeCohereFallback(reason, vendor, 1, seconds)
	if reason == CohereEmpty {
		return true, nil // An answer without words is a verdict on one clip, not on the pool.
	}
	return true, s.cohereFailed(ctx, 1)
}

const sweepCohereSQL = `WITH due AS (
		SELECT c.uid,c.chunk_key,CASE WHEN c.authorized_at IS NOT NULL THEN 'lease_expired'
			WHEN $1 THEN 'lane_off' ELSE 'queue_wait' END AS reason
		FROM session_chunks c
		WHERE c.route='cohere' AND c.state IN ('pending','reserved') AND c.result IS NULL
		  AND (c.state='pending' OR c.lease_until<=statement_timestamp())
		  AND (c.authorized_at IS NOT NULL OR $1 OR (c.received_at<=statement_timestamp()-$2::bigint*interval '1 microsecond'
			AND c.allowance_deadline IS NULL AND c.ready_at<'infinity'))
		ORDER BY c.received_at,c.uid,c.chunk_key LIMIT $3 FOR UPDATE SKIP LOCKED
	), moved AS (
		UPDATE session_chunks c SET ` + leaveCohere + `,
			ready_at=CASE WHEN c.allowance_deadline IS NULL AND c.ready_at<'infinity' THEN statement_timestamp() ELSE c.ready_at END
		FROM due d WHERE c.uid=d.uid AND c.chunk_key=d.chunk_key
		RETURNING d.reason,c.route,c.capture_end_s-c.capture_start_s AS seconds
	) SELECT reason,route,count(*),sum(seconds)::float8 FROM moved GROUP BY 1,2`

// SweepCohere moves chunks the lane did not serve in time to their vendor. off empties the lane,
// including chunks an allowance still holds. Those stay held on the vendor route.
func (s *Store) SweepCohere(ctx context.Context, off bool) error {
	for {
		rows, err := s.pool.Query(ctx, sweepCohereSQL, off, CohereMaxWait.Microseconds(), cohereSweep)
		if err != nil {
			return err
		}
		type moved struct {
			Reason  CohereFallback
			Vendor  session.Route
			Count   int
			Seconds float64
		}
		groups, err := pgx.CollectRows(rows, pgx.RowToStructByPos[moved])
		if err != nil {
			return err
		}
		total, lost := 0, 0
		for _, g := range groups {
			s.observeCohereFallback(g.Reason, g.Vendor, g.Count, g.Seconds)
			total += g.Count
			if g.Reason == CohereLeaseExpired {
				lost += g.Count
			}
		}
		if lost > 0 {
			if err = s.cohereFailed(ctx, lost); err != nil {
				return err
			}
		}
		if total < cohereSweep {
			return nil
		}
	}
}

func (s *Store) cohereFailed(ctx context.Context, count int) error {
	_, err := s.pool.Exec(ctx, `UPDATE cohere_lane SET
		closed_until=CASE WHEN failures+$1>=$2 THEN statement_timestamp()+$3::bigint*interval '1 microsecond' ELSE closed_until END,
		failures=CASE WHEN failures+$1>=$2 THEN 0 ELSE failures+$1 END`, count, cohereBreaker, coherePause.Microseconds())
	return err
}

// CohereServed records a transcript the lane settled and ends a run of failures.
func (s *Store) CohereServed(ctx context.Context, seconds float64) error {
	if s.observeCohereAudio != nil {
		s.observeCohereAudio("completed", seconds)
	}
	_, err := s.pool.Exec(ctx, "UPDATE cohere_lane SET failures=0 WHERE failures>0")
	return err
}

func (s *Store) observeCohereFallback(reason CohereFallback, vendor session.Route, count int, seconds float64) {
	if s.observeCohereLeft != nil {
		s.observeCohereLeft(reason, vendor, count)
		s.observeCohereAudio("fallback", seconds)
	}
}

// RegisterCohere exports the lane's outcomes. Queue depth and age are the route="cohere" series of
// omi_go_batch_route_*.
func (s *Store) RegisterCohere(reg *prometheus.Registry) {
	left := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_cohere_fallback_total",
		Help: "Chunks that left the Cohere GPU lane for a paid vendor, by reason and vendor.",
	}, []string{"reason", "vendor"})
	for _, reason := range []CohereFallback{CohereWorkerFailed, CohereReleased, CohereEmpty, CohereLeaseExpired, CohereWaited, CohereOff} {
		for _, vendor := range []session.Route{session.Modulate, session.Soniox} {
			left.WithLabelValues(string(reason), string(vendor))
		}
	}
	audio := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_cohere_audio_seconds_total",
		Help: "Capture seconds that ended their time in the Cohere GPU lane: completed there, or fallback to a vendor.",
	}, []string{"outcome"})
	for _, outcome := range []string{"completed", "fallback"} {
		audio.WithLabelValues(outcome)
	}
	reg.MustRegister(left, audio)
	s.observeCohereLeft = func(reason CohereFallback, vendor session.Route, count int) {
		left.WithLabelValues(string(reason), string(vendor)).Add(float64(count))
	}
	s.observeCohereAudio = func(outcome string, seconds float64) { audio.WithLabelValues(outcome).Add(seconds) }
}
