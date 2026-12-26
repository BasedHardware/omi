package main

import (
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

func newDeletionMetrics(registry *prometheus.Registry) func(string, string, string) {
	checks := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_session_vendor_deletion_checks_total", Help: "Deletion checks by boundary and outcome, including discarded provider replies."}, []string{"stage", "outcome"})
	missing := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_session_vendor_deletion_unavailable_total",
		Help: "Unavailable deletion checks by boundary and reason, one per failed check."}, []string{"stage", "reason"})
	for _, stage := range []string{"before", "soniox_post", "after"} {
		for _, reason := range sessionstore.DeletionFailureReasons() {
			missing.WithLabelValues(stage, reason)
		}
	}
	registry.MustRegister(checks, missing)
	return func(stage, outcome, reason string) {
		checks.WithLabelValues(stage, outcome).Inc()
		if outcome == "unavailable" {
			missing.WithLabelValues(stage, reason).Inc()
		}
	}
}
