package conversationviews

import (
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
)

// ReadMetrics count every conversation read Go does not answer with a row, or cuts short.
// Every label value is a fixed string: a route, a reason from routeReasons or a truncation
// cause, never an id or a value. A refusal goes to exactly one of two counters: deferred, a
// shape a URL-map rule keeps off Go (deferredReason), or refused, every other request Go
// answers without Python's row (503 or Python's 500); refused holds a rollout stage.
type ReadMetrics struct {
	refusedTotal   *prometheus.CounterVec
	deferredTotal  *prometheus.CounterVec
	truncatedTotal *prometheus.CounterVec
}

// deferredReason reports the refusals a URL-map rule can keep off Go, by route: offset > 0
// (pagefill's unsupported_shape), the phone app's first Home page (X-App-Platform ios or
// android) and compact rows (X-Omi-Home-List-Transcript: 1). Every other reason, on every
// route, is refused: the URL map cannot tell it apart, so a routed request of it is a 503.
func deferredReason(route, reason string) bool {
	return route == routeList && (reason == reasonUnsupported || reason == reasonPendingAudioList || reason == reasonCompactRows)
}

// classifiedReasons are the reasons classify gives a component error, on either route.
func classifiedReasons() []string {
	return []string{
		reasonUnsupported, reasonUnprovable, reasonWireUnproven, reasonRefillNonTimestamp,
		reasonWireInvalid, reasonVisibleRaises, reasonHomeRaises,
	}
}

// routeReasons is every reason each route counts. Every series is exported at zero from the
// start, so a gate reading a counter tells zero from not exported.
func routeReasons() map[string][]string {
	return map[string][]string{
		routeList: append([]string{
			conversations.ReasonQueryInvalid, conversations.ReasonDateOffset, reasonCursorPartial,
			reasonCompactRows, reasonCutoffMissing, reasonPendingAudioList, reasonRedisUnset,
			reasonAdmissionUnread, reasonTranscript, reasonRowprepRaises,
		}, classifiedReasons()...),
		routeDetail: append([]string{
			reasonPendingAudioCard, reasonEnrichmentOwed, reasonPaidLockHeal, reasonLiveRecapUnset,
			reasonAdmissionUnread, reasonIDUnaddressable, reasonSubscription, reasonSubscriptionUnread,
			reasonTranscript, reasonRowprepRaises,
		}, classifiedReasons()...),
	}
}

// NewReadMetrics registers the conversation read counters on reg, every route and reason
// series at zero.
func NewReadMetrics(reg prometheus.Registerer) (*ReadMetrics, error) {
	labels := []string{"route", "reason"}
	m := &ReadMetrics{
		refusedTotal: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_apid_conversation_read_refused_total",
			Help: "Conversation reads Go answers without Python's row (503, or 500 where Python raises) that no route rule keeps off Go, by route and reason.",
		}, labels),
		deferredTotal: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_apid_conversation_read_deferred_total",
			Help: "Conversation reads of a shape a URL-map rule keeps on Python (answered 503 if it reaches Go), by route and reason.",
		}, labels),
		truncatedTotal: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_apid_conversation_read_truncated_total",
			Help: "Conversation list pages cut short by the read budget, by route and cause (documents, deadline, loader).",
		}, []string{"route", "cause"}),
	}
	for _, c := range []prometheus.Collector{m.refusedTotal, m.deferredTotal, m.truncatedTotal} {
		if err := reg.Register(c); err != nil {
			return nil, err
		}
	}
	for route, reasons := range routeReasons() {
		for _, reason := range reasons {
			m.counter(route, reason).WithLabelValues(route, reason)
		}
	}
	return m, nil
}

// counter is the counter a route's refusal reason goes to.
func (m *ReadMetrics) counter(route, reason string) *prometheus.CounterVec {
	if deferredReason(route, reason) {
		return m.deferredTotal
	}
	return m.refusedTotal
}

func (m *ReadMetrics) refused(route string, r refusal) {
	if m != nil {
		m.counter(route, r.reason).WithLabelValues(route, r.reason).Inc()
	}
}

func (m *ReadMetrics) truncated(route, cause string) {
	if m != nil {
		m.truncatedTotal.WithLabelValues(route, cause).Inc()
	}
}
