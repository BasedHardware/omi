package conversationviews

import (
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homemode"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
)

// ReadMetrics count every conversation read Go does not answer with a row, or cuts short.
// Every label value is a fixed string: a route, a reason from routeReasons or a truncation
// cause, never an id or a value. A refusal goes to exactly one of two counters: deferred, a
// shape a URL-map rule keeps off Go (deferredReason), or refused, every other request Go
// answers without Python's row (503 or Python's 500); refused holds a rollout stage. A detail
// read handed to Python instead (forwardedReasons) goes to neither: forwardedTotal counts it.
type ReadMetrics struct {
	refusedTotal    *prometheus.CounterVec
	deferredTotal   *prometheus.CounterVec
	truncatedTotal  *prometheus.CounterVec
	homeFaultTotal  *prometheus.CounterVec
	forwardedTotal  *prometheus.CounterVec
	unreadableTotal *prometheus.CounterVec
}

// What a list goes on without: the values of omi_apid_conversation_list_unreadable_total.
const (
	unreadableTranscript = "transcript"       // the row is left out
	unreadableNotes      = "user_corrections" // the row is served without them
)

// forwardedReasons are the refusals of a detail read or status poll that Python answers instead.
func forwardedReasons() []string { return []string{reasonEnrichmentOwed, reasonPairingUnknown} }

// deferredReason reports the refusals a URL-map rule can keep off Go, by route: offset > 0
// (pagefill's unsupported_shape), the phone app's first Home page (X-App-Platform ios or
// android) and compact rows (X-Omi-Home-List-Transcript: 1). Every other reason, on every
// route, is refused: the URL map cannot tell it apart, so a routed request of it is a 503.
func deferredReason(route, reason string) bool {
	return route == routeList && (reason == reasonUnsupported || reason == reasonPendingAudioList || reason == conversations.ReasonCompactRows)
}

const routeActions = "convwrite"

// classifiedReasons are the reasons classify gives a component error, on either route.
func classifiedReasons() []string {
	return []string{
		reasonUnsupported, reasonUnprovable, reasonWireUnproven, reasonRefillNonTimestamp,
		reasonWireInvalid, reasonVisibleRaises, reasonHomeRaises, reasonMarkerUnread,
	}
}

// routeReasons is every reason each route counts. Every series is exported at zero from the
// start, so a gate reading a counter tells zero from not exported.
func routeReasons() map[string][]string {
	return map[string][]string{
		routeActions: {reasonPaidLockHeal},
		routeList: append([]string{
			conversations.ReasonQueryInvalid, conversations.ReasonDateOffset, conversations.ReasonCursorPartial,
			conversations.ReasonCompactRows, reasonCutoffMissing, reasonPendingAudioList, reasonRedisUnset,
			reasonAdmissionUnread, reasonTranscript, reasonRowprepRaises,
		}, classifiedReasons()...),
		routeDetail: append([]string{
			reasonPendingAudioCard, reasonPendingAudioRead, reasonEnrichmentOwed, reasonPaidLockHeal, reasonLiveRecapUnset,
			reasonAdmissionUnread, reasonIDUnaddressable, reasonSubscription, reasonSubscriptionUnread,
			reasonTranscript, reasonRowprepRaises, reasonDeletionUnread, reasonPairingUnknown,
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
		homeFaultTotal: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_apid_conversation_home_fault_total",
			Help: "Home negotiation reads that degraded to Python's fallback (a failed marker or cohort read, an unknown holdout admitted), by fault.",
		}, []string{"fault"}),
		forwardedTotal: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_apid_conversation_detail_fallback_total",
			Help: "Admitted detail reads and status polls handed to Python, by reason.",
		}, []string{"reason"}),
		unreadableTotal: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_apid_conversation_list_unreadable_total",
			Help: "Stored values that do not decode and that a conversation list went on without, by field.",
		}, []string{"field"}),
	}
	for _, c := range []prometheus.Collector{m.refusedTotal, m.deferredTotal, m.truncatedTotal, m.homeFaultTotal, m.forwardedTotal, m.unreadableTotal} {
		if err := reg.Register(c); err != nil {
			return nil, err
		}
	}
	for route, reasons := range routeReasons() {
		for _, reason := range reasons {
			m.counter(route, reason).WithLabelValues(route, reason)
		}
	}
	for _, fault := range []homemode.Fault{homemode.FaultMarkerRead, homemode.FaultCohortRead, homemode.FaultCohortMalformed, homemode.FaultHoldoutUnknown} {
		m.homeFaultTotal.WithLabelValues(string(fault))
	}
	for _, reason := range forwardedReasons() {
		m.forwardedTotal.WithLabelValues(reason)
	}
	m.unreadable(readmodel.Unreadable{})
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

// RefuseActionRecovery counts a refused lock check separately from detail GETs.
func (m *ReadMetrics) RefuseActionRecovery() {
	m.refused(routeActions, refusal{reasonPaidLockHeal, conversations.ErrUnsupported})
}

func (m *ReadMetrics) forwarded(r refusal) {
	if m != nil {
		m.forwardedTotal.WithLabelValues(r.reason).Inc()
	}
}

// homeFaults counts each degraded Home negotiation read, as Python's record_fallback does.
func (m *ReadMetrics) homeFaults(faults []homemode.Fault) {
	for _, fault := range faults {
		if m != nil {
			m.homeFaultTotal.WithLabelValues(string(fault)).Inc()
		}
	}
}

// unreadable counts what a page went on without, as Python's record_fallback does.
func (m *ReadMetrics) unreadable(lost readmodel.Unreadable) {
	if m != nil {
		m.unreadableTotal.WithLabelValues(unreadableTranscript).Add(float64(lost.Transcripts))
		m.unreadableTotal.WithLabelValues(unreadableNotes).Add(float64(lost.Notes))
	}
}

func (m *ReadMetrics) truncated(route, cause string) {
	if m != nil {
		m.truncatedTotal.WithLabelValues(route, cause).Inc()
	}
}
