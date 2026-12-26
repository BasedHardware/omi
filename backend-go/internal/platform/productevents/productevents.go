// Package productevents is Python's one omi_product_event_total counter
// (backend/utils/metrics.py:60-68) and the process-wide app_build cap of
// backend/utils/product_metrics.py:88-140, shared by every unit that records a product event.
package productevents

import (
	"sync"

	"github.com/prometheus/client_golang/prometheus"
)

// maxBuilds is MAX_APP_BUILDS: distinct app_build labels one process keeps before "unknown".
const maxBuilds = 128

// Counter records product events on the registry's single omi_product_event_total.
type Counter struct {
	events *prometheus.CounterVec
	mu     sync.Mutex
	builds map[string]bool
}

var (
	mu       sync.Mutex
	counters = map[prometheus.Registerer]*Counter{}
)

// For returns the registry's counter, registering it on first use. A nil registry records nothing.
func For(reg prometheus.Registerer) (*Counter, error) {
	if reg == nil {
		return nil, nil
	}
	mu.Lock()
	defer mu.Unlock()
	if c, ok := counters[reg]; ok {
		return c, nil
	}
	c := &Counter{
		events: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_product_event_total",
			Help: "Product events by bounded event, client kind, and app build. Counters are per-pod; alert queries must sum() across job=backend-listen-metrics. Never labeled by uid or raw version strings.",
		}, []string{"event", "client_kind", "app_build", "outcome", "source", "op"}),
		builds: map[string]bool{},
	}
	if err := reg.Register(c.events); err != nil {
		return nil, err
	}
	counters[reg] = c
	return c, nil
}

// Inc counts one event. A build past the process cap is recorded as "unknown".
func (c *Counter) Inc(event, kind, build, outcome, source, op string) {
	if c == nil {
		return
	}
	c.mu.Lock()
	if build != "unknown" && !c.builds[build] {
		if len(c.builds) >= maxBuilds {
			build = "unknown"
		} else {
			c.builds[build] = true
		}
	}
	c.mu.Unlock()
	c.events.WithLabelValues(event, kind, build, outcome, source, op).Inc()
}
