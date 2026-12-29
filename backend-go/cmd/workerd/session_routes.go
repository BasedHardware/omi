package main

import (
	"context"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// routeCollector serves the leader's last depth sample. The count reads every outstanding chunk,
// so it runs once a minute for the fleet and never on a scrape.
type routeCollector struct {
	losses                         *wordLossWindow
	store                          *sessionstore.Store
	leader                         *leader
	now                            func() time.Time
	attempts                       int
	pending, reserved, age, leases *prometheus.Desc

	mu       sync.Mutex
	last     []sessionstore.RouteDepth
	observed time.Time
}

// Count individual clean empty replies, including those above the quiet-upload limit.
func emptyReplyLengths(reg *prometheus.Registry) func(session.Route, float64, bool) {
	count := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_empty_reply_duration_total",
		Help: "Empty transcription replies by provider and reported duration relative to the clip.",
	}, []string{"provider", "result"})
	reg.MustRegister(count)
	for _, provider := range []session.Route{session.Modulate, session.Soniox} {
		for _, result := range []string{"ok", "missing_or_zero", "too_short"} {
			count.WithLabelValues(string(provider), result)
		}
	}
	return func(provider session.Route, ms float64, covers bool) {
		if provider != session.Modulate && provider != session.Soniox {
			return
		}
		result := "ok"
		if ms <= 0 {
			result = "missing_or_zero"
		} else if !covers {
			result = "too_short"
		}
		count.WithLabelValues(string(provider), result).Inc()
	}
}

func registerRoutes(reg *prometheus.Registry, s *sessionGPU, l *leader) map[session.Route]func() {
	s.store.RegisterRouteEvents(reg)
	desc := func(name, help string) *prometheus.Desc {
		return prometheus.NewDesc("omi_go_batch_route_"+name, help, []string{"route"}, nil)
	}
	c := &routeCollector{store: s.store, leader: l, now: time.Now, attempts: s.attemptCap(),
		pending:  desc("pending", "Pending chunks including held work across the fleet."),
		reserved: desc("reserved", "Reserved chunks across the fleet including expired leases."),
		age:      desc("oldest_runnable_age_seconds", "Age since intake of the oldest claimable chunk across the fleet, zero if empty."),
		leases:   desc("active_leases", "Unexpired reservations across the fleet. GPU execution is external."),
	}
	s.vendorSlots = prometheus.NewGaugeVec(prometheus.GaugeOpts{
		Name: "omi_go_batch_route_slots_in_use", Help: "Local vendor slots occupied from claim through release.",
	}, []string{"route"})
	s.slotSeconds = prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_route_slot_seconds_total", Help: "Local vendor slot residency recorded at release, including empty claims.",
	}, []string{"route"})
	limited := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_route_http_429_total", Help: "Vendor HTTP 429 responses, including retries and polls.",
	}, []string{"route"})
	count429 := make(map[session.Route]func())
	for _, route := range []session.Route{session.Soniox, session.Modulate} {
		count429[route] = limited.WithLabelValues(string(route)).Inc
		s.vendorSlots.WithLabelValues(string(route))
		s.slotSeconds.WithLabelValues(string(route))
	}
	reg.MustRegister(c, s.vendorSlots, s.slotSeconds, limited)
	s.routes = c
	return count429
}

func (c *routeCollector) Describe(ch chan<- *prometheus.Desc) {
	ch <- c.pending
	ch <- c.reserved
	ch <- c.age
	ch <- c.leases
}

func (c *routeCollector) refresh(ctx context.Context) error {
	if !c.leader.Acquire(ctx) {
		return nil
	}
	pass, cancel := context.WithTimeout(ctx, 14*time.Second)
	defer cancel()
	rows, err := c.store.RouteDepths(pass, c.attempts)
	if err != nil {
		return err
	}
	c.mu.Lock()
	c.last, c.observed = rows, c.now()
	c.mu.Unlock()
	if c.losses != nil {
		return c.losses.refresh(ctx, c.now())
	}
	return nil
}

func (c *routeCollector) Collect(ch chan<- prometheus.Metric) {
	c.mu.Lock()
	rows, observed := c.last, c.observed
	c.mu.Unlock()
	if !c.leader.Leading() || observed.IsZero() || c.now().Sub(observed) > ageFresh {
		return
	}
	depth := make(map[session.Route]sessionstore.RouteDepth, len(rows))
	for _, row := range rows {
		depth[row.Route] = row
	}
	for _, route := range []session.Route{session.Soniox, session.Modulate, session.GPU} {
		v := depth[route]
		ch <- prometheus.MustNewConstMetric(c.pending, prometheus.GaugeValue, float64(v.Pending), string(route))
		ch <- prometheus.MustNewConstMetric(c.reserved, prometheus.GaugeValue, float64(v.Reserved), string(route))
		ch <- prometheus.MustNewConstMetric(c.age, prometheus.GaugeValue, v.OldestSeconds, string(route))
		ch <- prometheus.MustNewConstMetric(c.leases, prometheus.GaugeValue, float64(v.LiveLeases), string(route))
	}
}
