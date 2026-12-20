package apix

import (
	"errors"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// metrics are the only HTTP metrics: a unit never registers its own request counter.
// Every label value comes from a closed set: the unit and route pattern are declared at
// Mount, the method and status class are bounded by rules, the reason is declared.
type metrics struct {
	requests *prometheus.CounterVec
	seconds  *prometheus.HistogramVec
	inflight *prometheus.GaugeVec
	fallback *prometheus.CounterVec
}

// Labels of a request no route matched.
const (
	unitNone       = "none"
	routeUnmatched = "unmatched"
)

// Limiter fallbacks: the two ways a limited route serves a request the limiter did not
// clear. Both are counted, so a fail-open path is never silent.
const (
	fallbackOutage = "outage_allowed"
	fallbackShadow = "shadow_refusal"
)

func newMetrics(reg prometheus.Registerer) (*metrics, error) {
	m := &metrics{
		requests: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_api_requests_total", Help: "API requests by unit, route pattern, method, status class and closed reason.",
		}, []string{"unit", "route", "method", "status_class", "reason"}),
		seconds: prometheus.NewHistogramVec(prometheus.HistogramOpts{
			Name: "omi_api_request_seconds", Help: "API request duration by unit, route pattern and method.",
			Buckets: prometheus.DefBuckets,
		}, []string{"unit", "route", "method"}),
		inflight: prometheus.NewGaugeVec(prometheus.GaugeOpts{
			Name: "omi_api_inflight", Help: "API requests being served, by unit.",
		}, []string{"unit"}),
		fallback: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_api_limiter_fallback_total",
			Help: "Requests a limited route served without the limiter's clearance: an outage on a fail-open route, or a refusal in shadow mode.",
		}, []string{"unit", "outcome"}),
	}
	var errs []error
	for _, c := range []prometheus.Collector{m.requests, m.seconds, m.inflight, m.fallback} {
		errs = append(errs, reg.Register(c))
	}
	if err := errors.Join(errs...); err != nil {
		return nil, errors.New("apix: the request metrics are already registered on this registry")
	}
	return m, nil
}

func (m *metrics) observe(unit, route, method string, status int, reason Reason, seconds float64) {
	method = rules.MethodLabel(method)
	m.requests.WithLabelValues(unit, route, method, rules.StatusClass(status), string(reason)).Inc()
	m.seconds.WithLabelValues(unit, route, method).Observe(seconds)
}
