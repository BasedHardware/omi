package main

import (
	"testing"

	"github.com/prometheus/client_golang/prometheus"
)

// TestUsageQuotaRefusalSeriesAtZero pins the BYOK refusal counter to the registry from
// startup, at 0, so an alert on it never waits for a first refusal to exist.
func TestUsageQuotaRefusalSeriesAtZero(t *testing.T) {
	b := &batch{metrics: prometheus.NewRegistry()}
	if _, err := b.usageQuota(); err != nil {
		t.Fatal(err)
	}
	families, err := b.metrics.Gather()
	if err != nil {
		t.Fatal(err)
	}
	for _, f := range families {
		if f.GetName() == "omi_apid_usage_quota_byok_refusals_total" {
			if v := f.GetMetric()[0].GetCounter().GetValue(); v != 0 {
				t.Fatal(v)
			}
			return
		}
	}
	t.Fatal("omi_apid_usage_quota_byok_refusals_total is not exported")
}
