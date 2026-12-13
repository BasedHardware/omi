package main

import (
	"context"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type custodyCollector struct {
	store         *sessionstore.Store
	clock         clock.Clock
	paid, missing *prometheus.Desc
}

func newCustodyCollector(s *sessionstore.Store, c clock.Clock) *custodyCollector {
	return &custodyCollector{store: s, clock: c,
		paid:    prometheus.NewDesc("omi_go_batch_paid_unprocessed_owners_over_24h", "Owners with an unexpired paid plan at intake and pending or reserved audio older than 24 hours.", nil, nil),
		missing: prometheus.NewDesc("omi_go_batch_retained_without_conversation_owners_over_2h", "Owners with retained audio older than two hours and no linked conversation.", nil, nil)}
}

func (c *custodyCollector) Describe(ch chan<- *prometheus.Desc) {
	ch <- c.paid
	ch <- c.missing
}

func (c *custodyCollector) Collect(ch chan<- prometheus.Metric) {
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	v, err := c.store.CustodyCounts(ctx, c.clock.Now())
	if err != nil {
		ch <- prometheus.NewInvalidMetric(c.paid, err)
		return
	}
	ch <- prometheus.MustNewConstMetric(c.paid, prometheus.GaugeValue, float64(v.PaidOverDay))
	ch <- prometheus.MustNewConstMetric(c.missing, prometheus.GaugeValue, float64(v.WithoutConversation))
}
