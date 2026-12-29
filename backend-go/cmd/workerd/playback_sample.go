package main

import (
	"context"
	"log/slog"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

const playbackInterval = 15 * time.Minute

type playbackCollector struct {
	last                           sessionstore.PlaybackSample
	observed                       time.Time
	idle                           time.Time // last tick without the lead, or the start of the first sample
	gaps, expiry, waiting, notKept *prometheus.Desc
	age                            *prometheus.Desc
}

func newPlaybackCollector() playbackCollector {
	return playbackCollector{
		age:     prometheus.NewDesc("omi_go_batch_session_audio_sample_age_seconds", "Seconds since the leader last completed a playback sample, or since it took over.", nil, nil),
		gaps:    prometheus.NewDesc("omi_go_batch_session_audio_unmarked", "Sampled sessions published in the last 14 days with an eligible piece and no playback mark.", nil, nil),
		expiry:  prometheus.NewDesc("omi_go_batch_session_audio_expiring", "Sampled unsettled pieces expiring in the next 48 hours, with or without a playback mark.", nil, nil),
		notKept: prometheus.NewDesc("omi_go_batch_session_audio_copy_not_kept", "Sampled pieces settled before staged copies were retained.", nil, nil),
		waiting: prometheus.NewDesc("omi_go_batch_session_audio_pull_waiting", "Sampled eligible marked pieces in pull mode, including outstanding leases.", nil, nil),
	}
}

// sample starts the leader's two gauge passes.
func (s *sessionRuntime) sample(ctx context.Context, logger *slog.Logger, group *sync.WaitGroup) {
	group.Go(func() { s.tick(ctx, logger, "playback_sample", playbackInterval, s.ages.refreshPlayback) })
	group.Go(func() { s.tick(ctx, logger, "age_sample", 30*time.Second, s.ages.refresh) })
}

func (c *ageCollector) refreshPlayback(ctx context.Context) error {
	leading := c.leader.Acquire(ctx)
	c.mu.Lock()
	if !leading || c.playback.idle.IsZero() {
		c.playback.idle = c.now()
	}
	c.mu.Unlock()
	if !leading {
		return nil
	}
	pass, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	sample, err := c.store.PlaybackSample(pass, c.now())
	if err != nil {
		return err
	}
	c.mu.Lock()
	c.playback.last, c.playback.observed = sample, c.now()
	c.mu.Unlock()
	return nil
}

func (p playbackCollector) collect(ch chan<- prometheus.Metric, now time.Time) {
	since := p.observed
	if p.idle.After(since) {
		since = p.idle
	}
	if !since.IsZero() {
		ch <- prometheus.MustNewConstMetric(p.age, prometheus.GaugeValue, now.Sub(since).Seconds())
	}
	if p.observed.IsZero() || now.Sub(p.observed) > 2*playbackInterval {
		return
	}
	ch <- prometheus.MustNewConstMetric(p.gaps, prometheus.GaugeValue, float64(p.last.Unmarked))
	ch <- prometheus.MustNewConstMetric(p.expiry, prometheus.GaugeValue, float64(p.last.Expiring))
	ch <- prometheus.MustNewConstMetric(p.notKept, prometheus.GaugeValue, float64(p.last.CopyNotKept))
	ch <- prometheus.MustNewConstMetric(p.waiting, prometheus.GaugeValue, float64(p.last.Waiting))
}
