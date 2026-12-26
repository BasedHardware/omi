package main

import (
	"context"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func newSessionFirestoreAccounting(registry *prometheus.Registry) docstore.Accounting {
	reads := prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_go_batch_session_store_billed_reads_total",
		Help: "Billed-equivalent Firestore document reads observed on the Go Batch session adapter.",
	})
	writes := prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_go_batch_session_store_billed_writes_total",
		Help: "Billed-equivalent Firestore document writes observed on the Go Batch session adapter.",
	})
	registry.MustRegister(reads, writes)
	return docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, count int) { reads.Add(float64(count)) },
		Write:   func(_, _, _ string) { writes.Inc() },
	}
}
