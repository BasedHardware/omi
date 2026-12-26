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

const (
	// custodyPassBudget covers the paged walk of a multi-million-chunk backlog.
	custodyPassBudget = 10 * time.Minute
	// custodyEvery is the pause between two full counts. They read every outstanding chunk, so a pass
	// that fails also waits: a slow database must not get the next pass at once.
	custodyEvery = 30 * time.Minute
	// custodyFresh is how long the counts are served after the pass that read them: past two missed passes.
	custodyFresh = 75 * time.Minute
)

// custodyCollector serves the last custody counts a background pass read.
// The counts walk the whole outstanding chunk set in bounded pages, so a scrape never
// runs them: a slow database leaves the gauges stale instead of failing /metrics. Only
// the leader replica runs the pass. A pass that fails or never finishes leaves the counts
// to expire after custodyFresh, and the failure counter and last-success time say so.
type custodyCollector struct {
	store         *sessionstore.Store
	clock         clock.Clock
	leader        *leader
	last          atomic.Pointer[custodyReading]
	tried         time.Time // of the last full count; only refresh uses it
	passes        *prometheus.CounterVec
	paid, missing *prometheus.Desc
	success, took *prometheus.Desc
	unpublished   *prometheus.GaugeVec
}

type custodyReading struct {
	counts sessionstore.Custody
	at     time.Time
	took   time.Duration
}

func newCustodyCollector(s *sessionstore.Store, c clock.Clock, l *leader) *custodyCollector {
	return &custodyCollector{store: s, clock: c, leader: l,
		passes: prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_custody_passes_total",
			Help: "Custody count passes run by the leader replica, by outcome (ok, error). The leader starts one every 30 minutes, so no ok pass for 90 minutes means the counts are blind."}, []string{"outcome"}),
		paid:    prometheus.NewDesc("omi_go_batch_paid_unprocessed_owners_over_24h", "Owners with an unexpired paid plan at intake and pending or reserved audio older than 24 hours.", nil, nil),
		missing: prometheus.NewDesc("omi_go_batch_retained_without_conversation_owners_over_2h", "Owners with retained audio older than two hours and no linked conversation.", nil, nil),
		success: prometheus.NewDesc("omi_go_batch_custody_last_success_timestamp_seconds", "Unix time of this replica's last successful custody pass.", nil, nil),
		took:    prometheus.NewDesc("omi_go_batch_custody_pass_duration_seconds", "Duration of this replica's last successful custody pass.", nil, nil),
		unpublished: prometheus.NewGaugeVec(prometheus.GaugeOpts{Name: "omi_go_batch_unpublished_sessions_over_1h",
			Help: "Sessions whose finished text has waited over an hour to reach a conversation, by owed step."}, []string{"step"})}
}

// refresh runs every minute. The unpublished count stops at an index range, so it runs each time; the
// owner counts run once per custodyEvery.
func (c *custodyCollector) refresh(ctx context.Context) error {
	if !c.leader.Acquire(ctx) {
		return nil
	}
	pass, cancel := context.WithTimeout(ctx, custodyPassBudget)
	defer cancel()
	start := c.clock.Now()
	create, update, unpublishedErr := c.store.UnpublishedSessions(pass, start)
	if unpublishedErr == nil {
		c.unpublished.WithLabelValues("create").Set(float64(create))
		c.unpublished.WithLabelValues("update").Set(float64(update))
	}
	if !c.tried.IsZero() && start.Sub(c.tried) < custodyEvery {
		return unpublishedErr
	}
	c.tried = start
	v, err := c.store.CustodyCounts(pass, start)
	if err != nil {
		c.passes.WithLabelValues("error").Inc()
		return errors.Join(unpublishedErr, err)
	}
	c.passes.WithLabelValues("ok").Inc()
	c.last.Store(&custodyReading{counts: v, at: c.clock.Now(), took: c.clock.Now().Sub(start)})
	return unpublishedErr
}

func (c *custodyCollector) Describe(ch chan<- *prometheus.Desc) {
	ch <- c.paid
	ch <- c.missing
	ch <- c.success
	ch <- c.took
	c.passes.Describe(ch)
	c.unpublished.Describe(ch)
}

// Collect omits the readings until the first pass succeeds, on a replica that no longer leads,
// and once they are older than custodyFresh. The pass counter always reports.
func (c *custodyCollector) Collect(ch chan<- prometheus.Metric) {
	c.passes.Collect(ch)
	c.unpublished.Collect(ch)
	v := c.last.Load()
	if v == nil || !c.leader.Leading() {
		return
	}
	ch <- prometheus.MustNewConstMetric(c.success, prometheus.GaugeValue, float64(v.at.Unix()))
	ch <- prometheus.MustNewConstMetric(c.took, prometheus.GaugeValue, v.took.Seconds())
	if c.clock.Now().Sub(v.at) > custodyFresh {
		return
	}
	ch <- prometheus.MustNewConstMetric(c.paid, prometheus.GaugeValue, float64(v.counts.PaidOverDay))
	ch <- prometheus.MustNewConstMetric(c.missing, prometheus.GaugeValue, float64(v.counts.WithoutConversation))
}
