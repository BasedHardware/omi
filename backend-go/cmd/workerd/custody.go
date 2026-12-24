package main

import (
	"context"
	"errors"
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
	unpublished   *prometheus.GaugeVec
}

func newCustodyCollector(s *sessionstore.Store, c clock.Clock) *custodyCollector {
	return &custodyCollector{store: s, clock: c,
		paid:    prometheus.NewDesc("omi_go_batch_paid_unprocessed_owners_over_24h", "Owners with an unexpired paid plan at intake and pending or reserved audio older than 24 hours.", nil, nil),
		missing: prometheus.NewDesc("omi_go_batch_retained_without_conversation_owners_over_2h", "Owners with retained audio older than two hours and no linked conversation.", nil, nil),
		unpublished: prometheus.NewGaugeVec(prometheus.GaugeOpts{Name: "omi_go_batch_unpublished_sessions_over_1h",
			Help: "Sessions whose finished text has waited over an hour to reach a conversation, by owed step."}, []string{"step"})}
}

func (c *custodyCollector) refresh(ctx context.Context) error {
	pass, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	create, update, unpublishedErr := c.store.UnpublishedSessions(pass, c.clock.Now())
	if unpublishedErr == nil {
		c.unpublished.WithLabelValues("create").Set(float64(create))
		c.unpublished.WithLabelValues("update").Set(float64(update))
	}
	v, err := c.store.CustodyCounts(pass, c.clock.Now())
	if err != nil {
		return errors.Join(unpublishedErr, err)
	}
	c.last.Store(&v)
	return unpublishedErr
}

func (c *custodyCollector) Describe(ch chan<- *prometheus.Desc) {
	ch <- c.paid
	ch <- c.missing
	c.unpublished.Describe(ch)
}

// Collect omits each gauge until its first successful read.
func (c *custodyCollector) Collect(ch chan<- prometheus.Metric) {
	c.unpublished.Collect(ch)
	v := c.last.Load()
	if v == nil {
		return
	}
	ch <- prometheus.MustNewConstMetric(c.paid, prometheus.GaugeValue, float64(v.PaidOverDay))
	ch <- prometheus.MustNewConstMetric(c.missing, prometheus.GaugeValue, float64(v.WithoutConversation))
}
