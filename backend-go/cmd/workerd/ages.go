package main

import (
	"context"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

// ageFresh is how long a sample is served. The pass runs every 30 s, so a leader that
// stops sampling leaves no series within three minutes instead of a frozen last value.
const ageFresh = 3 * time.Minute

// The backlog sample reads every held chunk, and can walk every session that waits for allowance to
// find the oldest one owed work. It runs every backlogEvery, also after a failure, and is served
// through two missed runs.
const (
	backlogEvery = 10 * time.Minute
	backlogFresh = 30 * time.Minute
)

// backlogReading is one backlog sample.
type backlogReading struct {
	owedAge float64
	held    sessionstore.HeldTotal
	at      time.Time
}

// owedAges reads the age of the oldest session the publisher owes work (sessionprivacy.Store).
type owedAges interface {
	OldestOwedAge(context.Context, time.Time) (float64, error)
}

// ageCollector serves the leader's last age and backlog samples. A replica that is not
// the leader, or whose sample is stale, exports no age series, so max() over the fleet
// is the leader's value and a missing sample is visible as an absent series.
type ageCollector struct {
	store  *sessionstore.Store
	owed   owedAges
	leader *leader
	now    func() time.Time
	// gpuAttempts is the GPU attempt cap the claim applies.
	gpuAttempts int
	samples     *prometheus.CounterVec

	mu       sync.Mutex
	last     sessionstore.Ages
	observed time.Time
	backlog  backlogReading

	tried time.Time // of the last backlog sample; only refresh uses it

	age, held, truncated, observedAt *prometheus.Desc
}

func newAgeCollector(store *sessionstore.Store, owed owedAges, l *leader, gpuAttempts int) *ageCollector {
	return &ageCollector{store: store, owed: owed, leader: l, now: time.Now, gpuAttempts: gpuAttempts,
		samples: prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_age_samples_total",
			Help: "Leader age sample attempts by outcome."}, []string{"outcome"}),
		age: prometheus.NewDesc("omi_go_batch_oldest_age_seconds",
			"Age of the oldest waiting Go Batch work, from the leader replica only. stage: unpublished_session (oldest session the publisher owes, read every 10 minutes), ready_chunk (oldest claimable pending chunk), held_chunk (oldest chunk parked for allowance or funding).", []string{"stage"}, nil),
		held: prometheus.NewDesc("omi_go_batch_held_audio_seconds",
			"Capture audio seconds of chunks held for allowance or funding, from the leader replica only, read every 10 minutes; a lower bound while omi_go_batch_held_audio_truncated is 1.", nil, nil),
		truncated: prometheus.NewDesc("omi_go_batch_held_audio_truncated",
			"1 when the held-audio sum stopped at its row cap.", nil, nil),
		observedAt: prometheus.NewDesc("omi_go_batch_age_observed_at_seconds",
			"Unix time of the leader's last successful age sample.", nil, nil)}
}

func (c *ageCollector) refresh(ctx context.Context) error {
	if !c.leader.Acquire(ctx) {
		return nil
	}
	pass, cancel := context.WithTimeout(ctx, 20*time.Second)
	defer cancel()
	v, err := c.store.AgeSample(pass, c.now(), c.gpuAttempts)
	if err != nil {
		c.samples.WithLabelValues("error").Inc()
		return err
	}
	c.samples.WithLabelValues("ok").Inc()
	c.mu.Lock()
	c.last, c.observed = v, c.now()
	c.mu.Unlock()
	return c.sampleBacklog(ctx)
}

// sampleBacklog refreshes the backlog sample when it is due. The other ages stay served if it fails.
func (c *ageCollector) sampleBacklog(ctx context.Context) error {
	if !c.tried.IsZero() && c.now().Sub(c.tried) < backlogEvery {
		return nil
	}
	c.tried = c.now()
	pass, cancel := context.WithTimeout(ctx, time.Minute)
	defer cancel()
	owed, err := c.owed.OldestOwedAge(pass, c.now())
	if err != nil {
		return err
	}
	held, err := c.store.HeldTotal(pass)
	if err != nil {
		return err
	}
	c.mu.Lock()
	c.backlog = backlogReading{owedAge: owed, held: held, at: c.now()}
	c.mu.Unlock()
	return nil
}

func (c *ageCollector) Describe(ch chan<- *prometheus.Desc) {
	ch <- c.age
	ch <- c.held
	ch <- c.truncated
	ch <- c.observedAt
	c.samples.Describe(ch)
}

func (c *ageCollector) Collect(ch chan<- prometheus.Metric) {
	c.samples.Collect(ch)
	c.mu.Lock()
	v, observed, backlog := c.last, c.observed, c.backlog
	c.mu.Unlock()
	if !c.leader.Leading() {
		return
	}
	if !observed.IsZero() && c.now().Sub(observed) <= ageFresh {
		ch <- prometheus.MustNewConstMetric(c.age, prometheus.GaugeValue, v.ReadyChunk, "ready_chunk")
		ch <- prometheus.MustNewConstMetric(c.age, prometheus.GaugeValue, v.HeldChunk, "held_chunk")
		ch <- prometheus.MustNewConstMetric(c.observedAt, prometheus.GaugeValue, float64(observed.Unix()))
	}
	if backlog.at.IsZero() || c.now().Sub(backlog.at) > backlogFresh {
		return
	}
	truncated := 0.0
	if backlog.held.Truncated {
		truncated = 1
	}
	ch <- prometheus.MustNewConstMetric(c.age, prometheus.GaugeValue, backlog.owedAge, "unpublished_session")
	ch <- prometheus.MustNewConstMetric(c.held, prometheus.GaugeValue, backlog.held.Seconds)
	ch <- prometheus.MustNewConstMetric(c.truncated, prometheus.GaugeValue, truncated)
}
