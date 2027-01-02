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

// ageCollector serves the leader's last age and held-audio sample. A replica that is not
// the leader, or whose sample is stale, exports no age series, so max() over the fleet
// is the leader's value and a missing sample is visible as an absent series.
type ageCollector struct {
	store  *sessionstore.Store
	leader *leader
	now    func() time.Time
	// gpuAttempts is the GPU attempt cap the claim applies.
	gpuAttempts int
	samples     *prometheus.CounterVec
	unpublished *prometheus.GaugeVec

	mu          sync.Mutex
	playback    playbackCollector
	retryCount  int64
	retrySample time.Time
	retries     *prometheus.Desc
	retryTime   *prometheus.Desc
	last        sessionstore.Ages
	observed    time.Time

	age, held, truncated, observedAt *prometheus.Desc
}

func newAgeCollector(store *sessionstore.Store, l *leader, gpuAttempts int) *ageCollector {
	return &ageCollector{playback: newPlaybackCollector(), store: store, leader: l, now: time.Now, gpuAttempts: gpuAttempts,
		retries:   prometheus.NewDesc("omi_go_batch_summary_retry_sessions", "Distinct published first-summary retries due from five minutes ago through 305 seconds ahead.", nil, nil),
		retryTime: prometheus.NewDesc("omi_go_batch_summary_retry_observed_seconds", "Unix time of the last successful summary retry sample.", nil, nil),
		unpublished: prometheus.NewGaugeVec(prometheus.GaugeOpts{Name: "omi_go_batch_unpublished_sessions_over_1h",
			Help: "Sessions whose finished text has waited over an hour to reach a conversation, by owed step."}, []string{"step"}),
		samples: prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_age_samples_total",
			Help: "Leader age and held-audio sample attempts by outcome."}, []string{"outcome"}),
		age: prometheus.NewDesc("omi_go_batch_oldest_age_seconds",
			"Age of the oldest waiting Go Batch work, from the leader replica only. stage: unpublished_session (oldest session the publisher owes), ready_chunk (oldest claimable pending chunk), held_chunk (oldest chunk parked for allowance or funding).", []string{"stage"}, nil),
		held: prometheus.NewDesc("omi_go_batch_held_audio_seconds",
			"Capture audio seconds of chunks held for allowance or funding, from the leader replica only; a lower bound while omi_go_batch_held_audio_truncated is 1.", nil, nil),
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
	return nil
}

func (c *ageCollector) Describe(ch chan<- *prometheus.Desc) {
	ch <- c.playback.age
	ch <- c.playback.gaps
	ch <- c.playback.expiry
	ch <- c.playback.waiting
	ch <- c.playback.notKept
	ch <- c.retries
	ch <- c.retryTime
	ch <- c.age
	ch <- c.held
	ch <- c.truncated
	ch <- c.observedAt
	c.samples.Describe(ch)
}

func (c *ageCollector) Collect(ch chan<- prometheus.Metric) {
	c.samples.Collect(ch)
	c.mu.Lock()
	retryCount, retrySample := c.retryCount, c.retrySample
	v, observed, playback := c.last, c.observed, c.playback
	c.mu.Unlock()
	if !c.leader.Leading() {
		return
	}
	now := c.now()
	playback.collect(ch, now)
	if !retrySample.IsZero() && now.Sub(retrySample) <= ageFresh {
		ch <- prometheus.MustNewConstMetric(c.retries, prometheus.GaugeValue, float64(retryCount))
		ch <- prometheus.MustNewConstMetric(c.retryTime, prometheus.GaugeValue, float64(retrySample.Unix()))
	}
	if observed.IsZero() || now.Sub(observed) > ageFresh {
		return
	}
	for stage, seconds := range map[string]float64{"unpublished_session": v.UnpublishedSession, "ready_chunk": v.ReadyChunk, "held_chunk": v.HeldChunk} {
		ch <- prometheus.MustNewConstMetric(c.age, prometheus.GaugeValue, seconds, stage)
	}
	truncated := 0.0
	if v.HeldTruncated {
		truncated = 1
	}
	ch <- prometheus.MustNewConstMetric(c.held, prometheus.GaugeValue, v.HeldAudioSeconds)
	ch <- prometheus.MustNewConstMetric(c.truncated, prometheus.GaugeValue, truncated)
	ch <- prometheus.MustNewConstMetric(c.observedAt, prometheus.GaugeValue, float64(observed.Unix()))
}

func (c *ageCollector) refreshSummaryRetries(ctx context.Context) error {
	if !c.leader.Acquire(ctx) {
		return nil
	}
	pass, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	n, err := c.store.SummaryRetrySessions(pass)
	if err != nil {
		return err
	}
	c.mu.Lock()
	c.retryCount, c.retrySample = n, c.now()
	c.mu.Unlock()
	return nil
}

func (c *ageCollector) refreshUnpublished(ctx context.Context) error {
	if !c.leader.Acquire(ctx) {
		return nil
	}
	pass, cancel := context.WithTimeout(ctx, 4*time.Minute)
	defer cancel()
	create, update, err := c.store.UnpublishedSessions(pass, c.now())
	if err != nil {
		return err
	}
	c.unpublished.WithLabelValues("create").Set(float64(create))
	c.unpublished.WithLabelValues("update").Set(float64(update))
	return nil
}
