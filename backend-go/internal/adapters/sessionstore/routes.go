package sessionstore

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// RegisterRouteEvents counts new chunks at the process committing the transition.
// Both admission servers use the same metric. Silence has no compute route.
func (s *Store) RegisterRouteEvents(reg *prometheus.Registry) {
	events := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_route_chunks_total",
		Help: "New compute admissions and committed compute reports by route. Excludes maintenance expiry and privacy fences. " +
			"A chunk the GPU hands to a vendor stays under gpu until it settles or fails.",
	}, []string{"route", "outcome"})
	for _, route := range []session.Route{session.GPU, session.Modulate, session.Soniox, session.Cohere} {
		for _, outcome := range []string{"admitted", "settled", "failed"} {
			events.WithLabelValues(string(route), outcome)
		}
	}
	handovers := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_gpu_handover_total",
		Help: "Chunks the GPU could not transcribe, by next step: modulate, soniox after Modulate gave no transcript, " +
			"no_speech (completed without a vendor call) or reopened by a new upload. " +
			"hold_expired counts chunks whose allowance hold ran out before a new upload started them again.",
	}, []string{"outcome"})
	for _, to := range []string{"modulate", "soniox", "no_speech", "reopened", "hold_expired"} {
		handovers.WithLabelValues(to)
	}
	interrupted := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_interrupted_chunks_total",
		Help: "Granted chunks that ended without a transcript, by the route that lost them, cause and outcome: " +
			"retried (GPU retry, or the one resend to the other vendor) or failed for good. Excludes failures the GPU reports.",
	}, []string{"route", "cause", "outcome"})
	for _, outcome := range []string{"retried", "failed"} {
		interrupted.WithLabelValues(string(session.GPU), string(leaseExpired), outcome)
		for _, route := range []session.Route{session.Modulate, session.Soniox} {
			for _, cause := range []VendorFailure{VendorRefused, VendorUnresolved, VendorNoWords, leaseExpired} {
				interrupted.WithLabelValues(string(route), string(cause), outcome)
			}
		}
	}
	interrupted.WithLabelValues(string(session.Soniox), string(VendorJobPending), "retried")
	reg.MustRegister(events, handovers, interrupted)
	s.observeInterrupted = func(route session.Route, cause VendorFailure, outcome string, count int) {
		interrupted.WithLabelValues(string(route), string(cause), outcome).Add(float64(count))
	}
	s.observeHandover = func(to string) { handovers.WithLabelValues(to).Inc() }
	s.observeRoute = func(route session.Route, outcome string) {
		if route == session.GPU || route == session.Modulate || route == session.Soniox || route == session.Cohere {
			events.WithLabelValues(string(route), outcome).Inc()
		}
	}
}

func (s *Store) observeAdmissions(out admittedUpload, err error) {
	if err != nil {
		return
	}
	s.observeAudio(AudioEvent{Kind: "admitted", Seconds: out.admittedSeconds})
	if s.observeRoute == nil {
		return
	}
	for _, route := range out.routes {
		s.observeRoute(route, "admitted")
	}
}

func (s *Store) observeHandoverTo(to string) {
	if s.observeHandover != nil {
		s.observeHandover(to)
	}
}

// RouteDepth describes the database-wide backlog. Pending includes parked
// work. Age starts at receipt and counts only work eligible for a claim.
type RouteDepth struct {
	Route                         session.Route
	Pending, Reserved, LiveLeases int64
	OldestSeconds                 float64
}

// Count only the active partial index. Probe each freshness class through session_claim_lane, which
// leaves out parked chunks: in plain receipt order every probe first walks the whole parked backlog.
const routeDepthSQL = `SELECT d.route,d.pending,d.reserved,d.live,
 COALESCE((SELECT max(o.age) FROM (VALUES (true),(false)) class(fresh) CROSS JOIN LATERAL (
 SELECT GREATEST(0,extract(epoch FROM statement_timestamp()-c.received_at))::float8 AS age
 FROM session_chunks c
 WHERE c.route=d.route AND ` + fresh + `=class.fresh AND c.state IN ('pending','reserved') AND c.object_uri IS NOT NULL
 AND c.ready_at < 'infinity' AND c.ready_at<=statement_timestamp()
 AND c.allowance_deadline IS NULL AND c.authorized_at IS NULL
 AND (c.state='pending' OR c.lease_until<=statement_timestamp())
 AND c.attempts < CASE c.route WHEN 'gpu' THEN $1::int WHEN 'cohere' THEN $3::int ELSE $2::int END
 AND EXISTS (SELECT FROM sessions s WHERE s.uid=c.uid AND s.session_id=c.session_id AND s.deleted_at IS NULL)
 AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=c.uid AND p.refused)
 AND ((c.route<>'gpu' AND NOT ` + failedOnce + `) OR c.metadata->>'funding'='byok' OR EXISTS (
   SELECT FROM queue_tenants t WHERE t.uid=c.uid COLLATE "default" AND t.entitlement_check_at IS NULL))
 ORDER BY c.received_at,c.chunk_key LIMIT 1) o),0)
 FROM (SELECT route,count(*) FILTER (WHERE state='pending') pending,
 count(*) FILTER (WHERE state='reserved') reserved,
 count(*) FILTER (WHERE lease_until>statement_timestamp()) live
 FROM session_chunks WHERE state IN ('pending','reserved') AND route IS NOT NULL
 GROUP BY route) d`

// RouteDepths returns one aggregate per active route, without owner or chunk identifiers.
func (s *Store) RouteDepths(ctx context.Context, gpuAttempts int) ([]RouteDepth, error) {
	rows, err := s.pool.Query(ctx, routeDepthSQL, gpuAttempts, DefaultMaxAttempts, cohereAttempts)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowToStructByPos[RouteDepth])
}

// ObserveGPUFailure records a terminal GPU failure reported outside Settle.
func (s *Store) ObserveGPUFailure() {
	if s.observeRoute != nil {
		s.observeRoute(session.GPU, "failed")
	}
}

// Limit the index range BEFORE any due, duration, lease or owner checks.
// Both freshness classes are foreground. The extra row detects an incomplete
// prefix. Keep the authority checks correlated to each candidate.
const foregroundSQL = `SELECT count(*), LEAST($2::bigint,count(*) FILTER (WHERE EXISTS (
 SELECT FROM sessions s JOIN queue_tenants t ON t.uid=s.uid COLLATE "default"
 WHERE s.uid=c.uid AND s.session_id=c.session_id AND ` + claimable + unusedClaimArgs + `
 OFFSET 0)))
 FROM (
 SELECT c.* FROM session_chunks c
 WHERE c.route='gpu' AND ` + foreground + ` IS TRUE
 AND c.state IN ('pending','reserved') AND c.ready_at<'infinity'
 AND c.allowance_deadline IS NULL AND c.authorized_at IS NULL
 ORDER BY ` + fresh + ` DESC,c.received_at,c.chunk_key LIMIT 4097
 ) c`

const foregroundSettings = `SET LOCAL statement_timeout='750ms';
 SET LOCAL plan_cache_mode=force_generic_plan; SET LOCAL jit=off;
 SET LOCAL enable_seqscan=off; SET LOCAL enable_bitmapscan=off; SET LOCAL enable_sort=off`

const foregroundPlan = "sample_foreground"

// Inspect the same prepared plan we execute. Planner preferences alone
// cannot prevent a table scan if the partial index becomes unavailable.
func checkForegroundPlan(ctx context.Context, tx pgx.Tx) error {
	if _, err := tx.Prepare(ctx, foregroundPlan, foregroundSQL); err != nil {
		return err
	}
	rows, err := tx.Query(ctx, "EXPLAIN EXECUTE "+foregroundPlan+"('gpu',1024,3600,0,0,3)")
	if err != nil {
		return err
	}
	lines, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		return err
	}
	for i, line := range lines {
		if strings.Contains(line, "Index Scan using session_claim_priority on session_chunks") && i+1 < len(lines) &&
			strings.Contains(lines[i+1], "Index Cond:") && strings.Contains(lines[i+1], "untrusted_capture") {
			return nil
		}
	}
	return errors.New("foreground index range unavailable")
}

// ForegroundUnits counts claimable GPU seeds at the deployed pool ceiling
// (worker.unitSeconds plus the same half-frame tolerance as Pull).
func (s *Store) ForegroundUnits(ctx context.Context, attempts int) (int, error) {
	ctx, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	const capUnits = 1024
	var seen, units int
	err := pgx.BeginTxFunc(ctx, s.pool, pgx.TxOptions{AccessMode: pgx.ReadOnly}, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, foregroundSettings); err != nil {
			return err
		}
		if err := checkForegroundPlan(ctx, tx); err != nil {
			return err
		}
		return tx.QueryRow(ctx, foregroundPlan, session.GPU, capUnits, 3600+0.5/16000, 0, 0, attempts).Scan(&seen, &units)
	})
	if err != nil {
		return 0, err
	}
	if seen > 4096 && units < capUnits {
		return 0, errors.New("incomplete foreground sample")
	}
	return units, nil
}
