package main

import (
	"context"
	"time"

	"github.com/prometheus/client_golang/prometheus"
)

func (m *metrics) registerCloseAdmission() {
	m.closeRefused = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_pusher_record_close_refusals_total", Help: "Close metadata calls refused before submission"}, []string{"reason"})
	m.closeRefused.WithLabelValues("admission")
	m.closeRefused.WithLabelValues("outstanding")
	m.closeFull = prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_pusher_record_close_outstanding_refusals_total", Help: "Close calls refused at the outstanding limit"})
	m.closeExpired = prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_pusher_record_close_abandoned_total", Help: "Close operations still outstanding at the deadline", ConstLabels: prometheus.Labels{"reason": "deadline"}})
	m.closeLate = prometheus.NewGauge(prometheus.GaugeOpts{Name: "omi_pusher_record_close_abandoned_outstanding", Help: "Close calls still running past the admission deadline"})
	m.registry.MustRegister(m.closeRefused, m.closeFull, m.closeExpired, m.closeLate)
}

// Match PusherRecordBarrier._close_metadata. The deadline frees an admission
// slot. Only return from the store frees an outstanding slot, so a late write
// cannot release the socket for abandonment while its outcome is unknown.
func (c *custodySession) admitClose(ctx context.Context) (context.Context, context.CancelFunc, bool) {
	r := c.drains
	if r == nil {
		call, cancel := context.WithTimeout(ctx, closeMetadataDeadline)
		return call, cancel, true
	}
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.activeCloses >= 4 {
		r.m.closeRefused.WithLabelValues("admission").Inc()
		return nil, nil, false
	}
	if r.outstandingCloses >= 12 {
		r.m.closeRefused.WithLabelValues("outstanding").Inc()
		r.m.closeFull.Inc()
		return nil, nil, false
	}
	r.activeCloses++
	r.outstandingCloses++
	call, cancel := context.WithTimeout(ctx, closeMetadataDeadline)
	late, done := false, false
	timer := time.AfterFunc(closeMetadataDeadline, func() {
		r.mu.Lock()
		defer r.mu.Unlock()
		if done {
			return
		}
		late = true
		r.activeCloses--
		r.m.closeExpired.Inc()
		r.m.closeLate.Inc()
	})
	return call, func() {
		cancel()
		r.mu.Lock()
		defer r.mu.Unlock()
		done = true
		r.outstandingCloses--
		if late {
			r.m.closeLate.Dec()
		} else {
			timer.Stop()
			r.activeCloses--
		}
	}, true
}

func (c *custodySession) retryAdmission(cid string) bool {
	c.retryAt[cid] = c.now().Add(uniformDelay(500*time.Millisecond, 2*time.Second))
	return false
}
