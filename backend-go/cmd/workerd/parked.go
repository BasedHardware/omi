package main

import (
	"context"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// The parked read walks the whole parked backlog, so it runs far less often than the age sample.
// A sample is withdrawn after two missed passes.
const (
	parkedEvery = 5 * time.Minute
	parkedFresh = 3 * parkedEvery
)

// parkedCollector serves the leader's last parked count, as ageCollector does for ages.
type parkedCollector struct {
	store  *sessionstore.Store
	leader *leader
	now    func() time.Time

	mu       sync.Mutex
	last     sessionstore.Parked
	observed time.Time

	chunks, people, truncated *prometheus.Desc
}

func newParkedCollector(store *sessionstore.Store, l *leader) *parkedCollector {
	return &parkedCollector{store: store, leader: l, now: time.Now,
		chunks: prometheus.NewDesc("omi_go_batch_parked_chunks",
			"Pending chunks parked for allowance or funding with an unexpired deadline, from the leader replica only, by route and time since parking (six days before the deadline). Includes chunks of deleted sessions and refused owners. A lower bound while omi_go_batch_parked_truncated is 1.", []string{"route", "age"}, nil),
		people: prometheus.NewDesc("omi_go_batch_parked_people",
			"Distinct owners of the chunks in omi_go_batch_parked_chunks, across routes and ages. A lower bound while omi_go_batch_parked_truncated is 1.", nil, nil),
		truncated: prometheus.NewDesc("omi_go_batch_parked_truncated",
			"1 when the parked read stopped at its row cap.", nil, nil)}
}

func (c *parkedCollector) refresh(ctx context.Context) error {
	if !c.leader.Acquire(ctx) {
		return nil
	}
	pass, cancel := context.WithTimeout(ctx, 14*time.Second)
	defer cancel()
	now := c.now()
	v, err := c.store.ParkedSample(pass, now)
	if err != nil {
		return err
	}
	c.mu.Lock()
	c.last, c.observed = v, now
	c.mu.Unlock()
	return nil
}

func (c *parkedCollector) Describe(ch chan<- *prometheus.Desc) {
	ch <- c.chunks
	ch <- c.people
	ch <- c.truncated
}

func (c *parkedCollector) Collect(ch chan<- prometheus.Metric) {
	c.mu.Lock()
	v, observed := c.last, c.observed
	c.mu.Unlock()
	if !c.leader.Leading() || observed.IsZero() || c.now().Sub(observed) > parkedFresh {
		return
	}
	for _, route := range []session.Route{session.Soniox, session.Modulate, session.GPU} {
		ages := v.Routes[route]
		for age, n := range map[string]int64{"lt_1d": ages.Under1d, "1d_3d": ages.From1dTo3d, "3d_6d": ages.From3dTo6d} {
			ch <- prometheus.MustNewConstMetric(c.chunks, prometheus.GaugeValue, float64(n), string(route), age)
		}
	}
	truncated := 0.0
	if v.Truncated {
		truncated = 1
	}
	ch <- prometheus.MustNewConstMetric(c.people, prometheus.GaugeValue, float64(v.People))
	ch <- prometheus.MustNewConstMetric(c.truncated, prometheus.GaugeValue, truncated)
}
