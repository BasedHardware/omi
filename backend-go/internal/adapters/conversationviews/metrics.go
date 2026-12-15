package conversationviews

import (
	"github.com/prometheus/client_golang/prometheus"
)

// ReadMetrics count every conversation read Go refuses or cuts short. Every label value is a
// fixed string: a route, a component's reason or a truncation cause, never an id or a value.
type ReadMetrics struct {
	refusedTotal   *prometheus.CounterVec
	truncatedTotal *prometheus.CounterVec
	cutoffMissing  prometheus.Counter
}

// NewReadMetrics registers the conversation read counters on reg.
func NewReadMetrics(reg prometheus.Registerer) (*ReadMetrics, error) {
	m := &ReadMetrics{
		refusedTotal: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_apid_conversation_read_refused_total",
			Help: "Conversation reads answered with a typed error instead of a row, by route and reason.",
		}, []string{"route", "reason"}),
		truncatedTotal: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_apid_conversation_read_truncated_total",
			Help: "Conversation list pages cut short by the read budget, by route and cause (documents, deadline, loader).",
		}, []string{"route", "cause"}),
		cutoffMissing: prometheus.NewCounter(prometheus.CounterOpts{
			Name: "omi_apid_conversation_read_cutoff_missing_total",
			Help: "v3 Home reads answered legacy because the owner has no stored Home cutoff, which Python would create.",
		}),
	}
	for _, c := range []prometheus.Collector{m.refusedTotal, m.truncatedTotal, m.cutoffMissing} {
		if err := reg.Register(c); err != nil {
			return nil, err
		}
	}
	return m, nil
}

func (m *ReadMetrics) refused(route, reason string) {
	if m != nil {
		m.refusedTotal.WithLabelValues(route, reason).Inc()
	}
}

func (m *ReadMetrics) truncated(route, cause string) {
	if m != nil {
		m.truncatedTotal.WithLabelValues(route, cause).Inc()
	}
}

// missingCutoff counts a negotiated Home read answered legacy because no usable cutoff is
// stored: Python would certify and create one, a write Go does not make.
func (m *ReadMetrics) missingCutoff() {
	if m != nil {
		m.cutoffMissing.Inc()
	}
}
