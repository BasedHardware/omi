package main

import (
	"testing"

	"github.com/prometheus/client_golang/prometheus"
)

func TestFinalizationFirestoreCountEstimateIsSeparate(t *testing.T) {
	t.Parallel()
	registry := prometheus.NewRegistry()
	accounting := newFinalizationFirestoreAccounting(registry)
	if accounting.ReadEstimate == nil {
		t.Fatal("missing Firestore count estimate callback")
	}
	accounting.ReadEstimate("count_lower_bound", 2)

	families, err := registry.Gather()
	if err != nil {
		t.Fatal(err)
	}
	var estimated, billed float64
	for _, family := range families {
		for _, metric := range family.GetMetric() {
			switch family.GetName() {
			case "omi_firestore_count_lower_bound_reads_by_caller_total":
				estimated += metric.GetCounter().GetValue()
			case "omi_firestore_billed_reads_by_caller_total":
				billed += metric.GetCounter().GetValue()
			}
		}
	}
	if estimated != 2 || billed != 0 {
		t.Fatalf("estimated reads = %v, billed reads = %v, want 2 and 0", estimated, billed)
	}
}
