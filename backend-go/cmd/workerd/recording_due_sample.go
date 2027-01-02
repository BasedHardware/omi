// Package main exports leader-gated queue depth and oldest-overdue gauges for active Go recordings.
// Only the sampler leader queries Postgres (every 30 s, 5 s timeout) and series expire after ageFresh.
package main

import (
	"context"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

const recordingDueSampleInterval = 30 * time.Second

type recordingDueCollector struct {
	last         sessionstore.RecordingDueSample
	observed     time.Time
	overdue, age *prometheus.Desc
}

func newRecordingDueCollector() recordingDueCollector {
	return recordingDueCollector{
		overdue: prometheus.NewDesc(
			"omi_go_batch_recordings_active_overdue",
			"Active overdue Go recordings waiting to be claimed by workerd (engine='go', state IN ('open','sealed','words_saved'), reason='', capped at 10000), from the leader replica only.",
			nil, nil,
		),
		age: prometheus.NewDesc(
			"omi_go_batch_recordings_active_overdue_oldest_seconds",
			"Elapsed seconds since deadline_at of the oldest active overdue Go recording (engine='go', state IN ('open','sealed','words_saved'), reason=''; 0 when none), from the leader replica only.",
			nil, nil,
		),
	}
}

func (c *ageCollector) refreshRecordingDue(ctx context.Context) error {
	if !c.leader.Acquire(ctx) {
		c.mu.Lock()
		c.recordingDue.last = sessionstore.RecordingDueSample{}
		c.recordingDue.observed = time.Time{}
		c.mu.Unlock()
		return nil
	}
	pass, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	sample, err := c.store.ActiveOverdueRecordings(pass, c.now())
	if err != nil {
		return err
	}
	c.mu.Lock()
	c.recordingDue.last, c.recordingDue.observed = sample, c.now()
	c.mu.Unlock()
	return nil
}

func (r recordingDueCollector) collect(ch chan<- prometheus.Metric, now time.Time) {
	if r.observed.IsZero() || now.Sub(r.observed) > ageFresh {
		return
	}
	ch <- prometheus.MustNewConstMetric(r.overdue, prometheus.GaugeValue, float64(r.last.ActiveOverdue))
	ch <- prometheus.MustNewConstMetric(r.age, prometheus.GaugeValue, r.last.OldestSeconds)
}
