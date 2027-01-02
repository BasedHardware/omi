package main

import (
	"context"
	"strconv"
	"strings"
	"sync"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Live submissions leave a quarter of the pod budget for disconnect tails.
type pcmBudget struct {
	mu          sync.Mutex
	limit, used int64
}

func pcmLimit(raw string) int64 {
	n, err := strconv.ParseInt(strings.TrimSpace(raw), 10, 43)
	if err != nil || n < 27 {
		return 0
	}
	return n << 20
}

func (b *pcmBudget) admit(size int64, tail bool) bool {
	if b == nil || b.limit == 0 {
		return true
	}
	limit := b.limit
	if !tail {
		limit -= limit / 4
	}
	b.mu.Lock()
	defer b.mu.Unlock()
	if size > limit-b.used {
		return false
	}
	b.used += size
	return true
}

func (b *pcmBudget) settle(size int64) {
	if b == nil || b.limit == 0 {
		return
	}
	b.mu.Lock()
	b.used = max(0, b.used-size)
	b.mu.Unlock()
}

func (c *custodySession) admitWindow(ctx context.Context, w pushd.Window, tail bool) bool {
	if w.ConversationID != "" && !c.renew(ctx, w.ConversationID) {
		return false
	}
	if c.pcm.admit(int64(len(w.PCM)), tail) {
		return true
	}
	stage := "live"
	if tail {
		stage = "tail"
		c.scanHeld(ctx, w.ConversationID)
	}
	c.m.pcmRefused.WithLabelValues(stage).Inc()
	return false
}

// Python requests a projection scan even when a refused or unresolved window holds the producer.
func (c *custodySession) scanHeld(ctx context.Context, cid string) {
	if cid != "" && !c.marked[cid] {
		c.owed[cid] = true
		c.markDebt(ctx)
	}
}

func (c *custodySession) storeWindow(ctx context.Context, sealed pushd.SealedWindow, tail bool) (pushd.Receipt, error) {
	size := int64(len(sealed.Window().PCM))
	c.m.pcmInflight.Add(float64(size))
	defer c.m.pcmInflight.Sub(float64(size))
	defer c.pcm.settle(size)
	defer c.m.observeWork("custody_commit")()
	// The caller holds custodyMu and this window's PCM budget until Commit returns, and ctx
	// lives as long as the process. A commit cut off here has an unknown outcome.
	call, cancel := context.WithTimeout(ctx, commitDeadline)
	defer cancel()
	receipt, err := c.writer.Commit(call, c.uid, c.encrypted, sealed)
	if err == nil {
		c.m.audioCommitted.Inc()
	} else {
		c.m.audioFailed.WithLabelValues("commit", "other").Inc()
		stage := "commit"
		if tail {
			stage = "window_tail"
		}
		c.m.prevented.WithLabelValues(stage).Inc()
		c.m.lastRisk.SetToCurrentTime()
	}
	return receipt, err
}

func (m *metrics) registerStoragePCM() {
	m.pcmInflight = prometheus.NewGauge(prometheus.GaugeOpts{Name: "omi_pusher_storage_pcm_inflight_bytes", Help: "PCM bytes currently submitted to storage"})
	m.pcmLimit = prometheus.NewGauge(prometheus.GaugeOpts{Name: "omi_pusher_storage_pcm_budget_limit_bytes", Help: "Process storage PCM limit in bytes, zero disables admission"})
	m.pcmRefused = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_pusher_storage_pcm_refusals_total", Help: "PCM submissions refused before storage"}, []string{"stage"})
	m.audioCommitted = prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_audio_custody_commits_total", Help: "Immutable media and manifest receipts committed"})
	m.audioFailed = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_audio_custody_failures_total", Help: "Audio custody failures without an acknowledgement"}, []string{"stage", "reason"})
	m.prevented = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_audio_custody_would_drop_total", Help: "Prevented pre-durability audio drops"}, []string{"stage"})
	m.lastRisk = prometheus.NewGauge(prometheus.GaugeOpts{Name: "omi_audio_custody_last_risk_timestamp_seconds", Help: "Latest custody failure"})
	m.barrierFailures = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_pusher_record_barrier_failures_total", Help: "Record barrier metadata failures"}, []string{"stage"})
	m.registry.MustRegister(m.pcmInflight, m.pcmLimit, m.pcmRefused, m.audioCommitted, m.audioFailed, m.prevented, m.lastRisk, m.barrierFailures)
	for _, stage := range []string{"live", "tail", "unknown"} {
		m.pcmRefused.WithLabelValues(stage)
	}
	for _, stage := range []string{"commit", "window_tail"} {
		m.prevented.WithLabelValues(stage)
	}
	m.audioFailed.WithLabelValues("commit", "other")
	for _, stage := range []string{"begin", "finish", "seal", "failure_marker", "capacity", "abandon"} {
		m.barrierFailures.WithLabelValues(stage)
	}
}
