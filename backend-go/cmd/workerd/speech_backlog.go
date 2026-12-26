package main

import (
	"context"
	"sync/atomic"
	"time"

	"github.com/prometheus/client_golang/prometheus"
)

type speechReading struct {
	count  int64
	oldest float64
	at     time.Time
}

type speechBacklog struct {
	leader        *leader
	read          func(context.Context) (int64, float64, error)
	now           func() time.Time
	last          atomic.Pointer[speechReading]
	count, oldest *prometheus.Desc
}

func newSpeechBacklog(l *leader, read func(context.Context) (int64, float64, error)) *speechBacklog {
	return &speechBacklog{
		leader: l, read: read, now: time.Now,
		count:  prometheus.NewDesc("omi_go_batch_overdue_speech_chunks", "Complete chunks with speech_due still pending two hours after settlement.", nil, nil),
		oldest: prometheus.NewDesc("omi_go_batch_overdue_speech_oldest_age_seconds", "Age since settlement of the oldest overdue speech_due chunk at sampling time. Zero for an empty backlog.", nil, nil),
	}
}

func (c *speechBacklog) refresh(ctx context.Context) error {
	if !c.leader.Acquire(ctx) {
		c.last.Store(nil)
		return nil
	}
	pass, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	n, age, err := c.read(pass)
	if err != nil {
		c.last.Store(nil)
		return err
	}
	c.last.Store(&speechReading{n, age, c.now()})
	return nil
}

func (c *speechBacklog) Describe(ch chan<- *prometheus.Desc) {
	ch <- c.count
	ch <- c.oldest
}

func (c *speechBacklog) Collect(ch chan<- prometheus.Metric) {
	v := c.last.Load()
	if v == nil || !c.leader.Leading() || c.now().Sub(v.at) > 6*time.Minute {
		return
	}
	ch <- prometheus.MustNewConstMetric(c.count, prometheus.GaugeValue, float64(v.count))
	ch <- prometheus.MustNewConstMetric(c.oldest, prometheus.GaugeValue, v.oldest)
}
