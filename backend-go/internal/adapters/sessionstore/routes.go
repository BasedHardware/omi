package sessionstore

import (
	"context"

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
	for _, route := range []session.Route{session.GPU, session.Modulate, session.Soniox} {
		for _, outcome := range []string{"admitted", "settled", "failed"} {
			events.WithLabelValues(string(route), outcome)
		}
	}
	handovers := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_gpu_handover_total",
		Help: "Chunks the GPU could not transcribe, by next step: modulate, soniox after Modulate gave no transcript, " +
			"no_speech (completed without a vendor call) or reopened by a new upload.",
	}, []string{"outcome"})
	for _, to := range []string{"modulate", "soniox", "no_speech", "reopened"} {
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
		if route == session.GPU || route == session.Modulate || route == session.Soniox {
			events.WithLabelValues(string(route), outcome).Inc()
		}
	}
}

func (s *Store) observeAdmissions(out admittedUpload, err error) {
	if err != nil {
		return
	}
	s.observeAudio(AudioEvent{Kind: "admitted", Seconds: out.admittedSeconds})
	s.observeAudio(AudioEvent{Kind: "completed", Outcome: "silence", Seconds: out.silentSeconds})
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
// ForegroundRunnable is the same eligible work without late or untrusted
// captures, which wait for idle capacity. It stops at runnableCap.
type RouteDepth struct {
	Route                         session.Route
	Pending, Reserved, LiveLeases int64
	OldestSeconds                 float64
	ForegroundRunnable            int64
}

// runnableCap bounds the count behind the GPU autoscaler. At 41
// units per worker it asks for 48 workers, past any fleet maximum in use.
const runnableCap = 2000

// runnableChunk is the claim's eligibility for one route of the outer row d.
const runnableChunk = `c.route=d.route AND c.state IN ('pending','reserved') AND c.object_uri IS NOT NULL
 AND c.ready_at < 'infinity' AND c.ready_at<=statement_timestamp()
 AND c.allowance_deadline IS NULL AND c.authorized_at IS NULL
 AND (c.state='pending' OR c.lease_until<=statement_timestamp())
 AND c.attempts < CASE WHEN c.route='gpu' THEN $1::int ELSE $2::int END
 AND EXISTS (SELECT FROM sessions s WHERE s.uid=c.uid AND s.session_id=c.session_id AND s.deleted_at IS NULL)
 AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=c.uid AND p.refused)
 AND ((c.route<>'gpu' AND NOT ` + failedOnce + `) OR c.metadata->>'funding'='byok' OR EXISTS (
   SELECT FROM queue_tenants t WHERE t.uid=c.uid COLLATE "default" AND t.entitlement_check_at IS NULL))`

// Count only the active partial index. Probe eligibility in receipt order
// so the age calculation can stop at the first runnable chunk per route.
const routeDepthSQL = `SELECT d.route,d.pending,d.reserved,d.live,
 COALESCE((SELECT GREATEST(0,extract(epoch FROM statement_timestamp()-c.received_at))::float8
 FROM session_chunks c WHERE ` + runnableChunk + `
 ORDER BY c.received_at LIMIT 1),0),
 (SELECT count(*) FROM (SELECT FROM session_chunks c WHERE ` + runnableChunk + `
 AND ` + foreground + ` IS TRUE LIMIT $3::int) r)
 FROM (SELECT route,count(*) FILTER (WHERE state='pending') pending,
 count(*) FILTER (WHERE state='reserved') reserved,
 count(*) FILTER (WHERE lease_until>statement_timestamp()) live
 FROM session_chunks WHERE state IN ('pending','reserved') AND route IS NOT NULL
 GROUP BY route) d`

// RouteDepths returns one aggregate per active route, without owner or chunk identifiers.
func (s *Store) RouteDepths(ctx context.Context, gpuAttempts int) ([]RouteDepth, error) {
	rows, err := s.pool.Query(ctx, routeDepthSQL, gpuAttempts, DefaultMaxAttempts, runnableCap)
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
