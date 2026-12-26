// Package writeacct counts the writes apid's write waves make, per route, so a ramp gate
// can bound write failures and see that each write path ran (SCA-9189).
//
// A store calls Record with the effect it attempted and the outcome. The route comes from
// the request scope that apix opens through Config.RequestScope; outside a counted request
// Record does nothing, so the same store serves other binaries and tests unchanged.
package writeacct

import (
	"context"
	"errors"
	"net/http"
	"sync/atomic"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Effect is one kind of persisted write.
type Effect string

// The W1 effects.
const (
	DeveloperCredential Effect = "developer_credential" // dev_api_keys/{key_id}.last_used_at
	ActivityUser        Effect = "activity_user"        // users/{uid} last_active_* and platform fields
	ActivityDevice      Effect = "activity_device"      // users/{uid}/client_devices/{device}
	UsageRow            Effect = "usage_row"            // users/{uid}/desktop_daily_usage/{date}__{device}
	TZSeed              Effect = "tz_seed"              // users/{uid}.time_zone and the recap schedule
	Onboarding          Effect = "onboarding"           // users/{uid}.onboarding.*
	Geolocation         Effect = "geolocation"          // Redis users:{uid}:geolocation
	TZHint              Effect = "tz_hint"              // Redis desktop_usage_time_zone_known hint
	PrivacyToken        Effect = "privacy_token"        // batch_pipeline_privacy/{sha256(uid)}.memo_token rotation
	PrivacyWindow       Effect = "privacy_window"       // Redis batch-privacy-write-window:v1 invalidation marker
)

// Store is the label for where the effect is persisted.
func (e Effect) Store() string {
	switch e {
	case Geolocation, TZHint, PrivacyWindow:
		return "redis"
	case DeveloperCredential, ActivityUser, ActivityDevice, UsageRow, TZSeed, Onboarding, PrivacyToken:
		return "firestore"
	}
	return "unknown"
}

// Outcome is how one write attempt ended.
type Outcome string

// The outcomes. Only Committed and Error are write attempts; skips are not, and neither
// are correct refusals.
const (
	Committed        Outcome = "committed"
	SkippedThrottle  Outcome = "skipped_throttle"  // the activity throttle was held
	SkippedUnchanged Outcome = "skipped_unchanged" // nothing new to write
	SkippedKnown     Outcome = "skipped_known"     // the value was already present
	Refused          Outcome = "refused"           // the request was answered 4xx before any write
	Fenced           Outcome = "fenced"            // the account is being deleted (store fence or 403 gate)
	Error            Outcome = "error"
)

// Outcomes lists every outcome, in label order.
func Outcomes() []Outcome {
	return []Outcome{Committed, SkippedThrottle, SkippedUnchanged, SkippedKnown, Refused, Fenced, Error}
}

// Result is the outcome of an attempted write that returned err.
func Result(err error) Outcome {
	switch {
	case err == nil:
		return Committed
	case errors.Is(err, docstore.ErrOwnerDeleting):
		return Fenced
	}
	return Error
}

// Meter owns omi_apid_write_total and omi_apid_write_failed_requests_total.
type Meter struct {
	writes, failed *prometheus.CounterVec
	primary        map[string]Effect
}

// New registers both counters, labelled by "METHOD pattern" routes, and creates every
// series of routes at 0, so a scrape shows a route before its first write. Each route's
// first effect is its primary one, which carries refusals made before any write.
func New(reg prometheus.Registerer, routes map[string][]Effect) (*Meter, error) {
	m := &Meter{
		writes: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_apid_write_total",
			Help: "Writes by route, store, effect and outcome; committed and error are attempts.",
		}, []string{"route", "store", "effect", "outcome"}),
		failed: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_apid_write_failed_requests_total",
			Help: "Requests answered below 500 with at least one write error, counted once each.",
		}, []string{"route"}),
		primary: make(map[string]Effect, len(routes)),
	}
	if err := errors.Join(reg.Register(m.writes), reg.Register(m.failed)); err != nil {
		return nil, err
	}
	for route, effects := range routes {
		if len(effects) == 0 {
			return nil, errors.New("writeacct: a route needs a primary effect")
		}
		m.primary[route] = effects[0]
		m.failed.WithLabelValues(route)
		for _, e := range effects {
			for _, o := range Outcomes() {
				m.writes.WithLabelValues(route, e.Store(), string(e), string(o))
			}
		}
	}
	return m, nil
}

type scopeKey struct{}

type request struct {
	m                *Meter
	route            string
	recorded, failed atomic.Bool
}

// Scope is an apix.Config.RequestScope for the meter's routes. When a request ends:
//   - below 500 after a write error, it counts once as failed, so with the load balancer's
//     5xx count each failed request is counted once;
//   - 4xx with no write recorded (authentication, validation, rate limit, the deletion
//     gate), it counts the primary effect as fenced for 403 and refused otherwise.
func (m *Meter) Scope(ctx context.Context, method, pattern string) (context.Context, func(status int)) {
	route := method + " " + pattern
	primary, ok := m.primary[route]
	if !ok {
		return ctx, func(int) {}
	}
	r := &request{m: m, route: route}
	return context.WithValue(ctx, scopeKey{}, r), func(status int) {
		switch {
		case r.failed.Load() && status < http.StatusInternalServerError:
			m.failed.WithLabelValues(route).Inc()
		case r.recorded.Load() || status < http.StatusBadRequest || status >= http.StatusInternalServerError:
		case status == http.StatusForbidden:
			m.writes.WithLabelValues(route, primary.Store(), string(primary), string(Fenced)).Inc()
		default:
			m.writes.WithLabelValues(route, primary.Store(), string(primary), string(Refused)).Inc()
		}
	}
}

// Record counts one write outcome for the request in ctx.
func Record(ctx context.Context, e Effect, o Outcome) {
	r, ok := ctx.Value(scopeKey{}).(*request)
	if !ok {
		return
	}
	r.m.writes.WithLabelValues(r.route, e.Store(), string(e), string(o)).Inc()
	r.recorded.Store(true)
	if o == Error {
		r.failed.Store(true)
	}
}
