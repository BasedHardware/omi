package main

import (
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func newFinalizationFirestoreAccounting(registry *prometheus.Registry) docstore.Accounting {
	readLabels := []string{"collection", "kind", "caller", "engine", "population"}
	reads := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_firestore_billed_reads_by_caller_total",
		Help: "Billed-equivalent Firestore reads by collection, kind, and bounded call site.",
	}, readLabels)
	estimates := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_firestore_count_lower_bound_reads_by_caller_total",
		Help: "Match-derived lower bound on Firestore count reads without execution stats.",
	}, readLabels)
	writes := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_firestore_billed_writes_by_caller_total",
		Help: "Billed-equivalent Firestore writes by collection, op, and bounded call site.",
	}, []string{"collection", "op", "caller", "engine", "population"})
	registry.MustRegister(reads, estimates, writes)
	return docstore.Accounting{
		Enabled: finalization.OrdinarySyncWork,
		Read: func(collection, kind, caller string, count int) {
			reads.WithLabelValues(collection, kind, caller, "go", "ordinary_sync").Add(float64(count))
		},
		ReadEstimate: func(kind string, count int) {
			// Count estimates carry no collection information.
			estimates.WithLabelValues("other", kind, "workerd:run_aggregation_query", "go", "ordinary_sync").Add(float64(count))
		},
		Write: func(collection, operation, caller string) {
			writes.WithLabelValues(collection, operation, caller, "go", "ordinary_sync").Inc()
		},
	}
}
