package main

import (
	"context"
	"sync/atomic"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// custodyCollector serves the last custody counts a background pass read.
// The counts join the whole outstanding chunk set, so a scrape never runs
// them: a slow database leaves the gauges stale instead of failing /metrics.
type custodyCollector struct {
	store         *sessionstore.Store
	clock         clock.Clock
	last          atomic.Pointer[sessionstore.Custody]
	paid, missing *prometheus.Desc
}

func registerCustodyMetrics(registry *prometheus.Registry, store *sessionstore.Store) (*custodyCollector, *prometheus.CounterVec) {
	custody := newCustodyCollector(store, clock.System{})
	registry.MustRegister(custody)
	custodyFailures := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_custody_failures_total",
		Help: "External Go Batch custody failures observed by workerd.",
	}, []string{"reason"})
	for _, reason := range []string{"epoch_sealed", "receipt_conflict", "seal_error", "sealed_receipts_error"} {
		custodyFailures.WithLabelValues(reason)
	}
	registry.MustRegister(custodyFailures)
	return custody, custodyFailures
}

func newCustodyCollector(s *sessionstore.Store, c clock.Clock) *custodyCollector {
	return &custodyCollector{store: s, clock: c,
		paid:    prometheus.NewDesc("omi_go_batch_paid_unprocessed_owners_over_24h", "Owners with an unexpired paid plan at intake and pending or reserved audio older than 24 hours.", nil, nil),
		missing: prometheus.NewDesc("omi_go_batch_retained_without_conversation_owners_over_2h", "Owners with retained audio older than two hours and no linked conversation.", nil, nil)}
}

func (c *custodyCollector) refresh(ctx context.Context) error {
	pass, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	v, err := c.store.CustodyCounts(pass, c.clock.Now())
	if err != nil {
		return err
	}
	c.last.Store(&v)
	return nil
}

func (c *custodyCollector) Describe(ch chan<- *prometheus.Desc) {
	ch <- c.paid
	ch <- c.missing
}

// Collect omits both gauges until the first pass succeeds.
func (c *custodyCollector) Collect(ch chan<- prometheus.Metric) {
	v := c.last.Load()
	if v == nil {
		return
	}
	ch <- prometheus.MustNewConstMetric(c.paid, prometheus.GaugeValue, float64(v.PaidOverDay))
	ch <- prometheus.MustNewConstMetric(c.missing, prometheus.GaugeValue, float64(v.WithoutConversation))
}
