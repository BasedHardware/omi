package main

import (
	"context"
	"errors"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	vendorPauseAfter = 5
	vendorPauseMin   = time.Minute
	vendorPauseMax   = 5 * time.Minute
)

// One chunk makes at most DefaultMaxAttempts possibly billed sends to a vendor. The
// pause needs more failures than that, so audio that breaks a healthy vendor cannot
// pause it alone. This stops compiling if that changes.
const _ = uint(vendorPauseAfter - sessionstore.DefaultMaxAttempts - 1)

// vendorDown is why a vendor cannot serve anyone, not why one chunk failed.
// Credentials and balance need a person; an outage ends by itself.
type vendorDown string

const (
	vendorServing     vendorDown = ""
	vendorOutage      vendorDown = "outage"
	vendorCredentials vendorDown = "credentials"
	vendorBalance     vendorDown = "balance"
)

func classifyVendorDown(err error) vendorDown {
	if err == nil {
		return vendorServing
	}
	if errors.Is(err, context.DeadlineExceeded) || errors.Is(err, speech.ErrJobPending) {
		return vendorOutage
	}
	switch queue.FromError(err, speech.CauseInput) {
	case queue.Fail(speech.CauseManagedKey):
		return vendorCredentials
	case queue.Fail(speech.CauseProviderBudget):
		return vendorBalance
	case queue.Fail(speech.CauseUnresolved), queue.Fail(speech.CauseProviderRateLimit):
		return vendorOutage
	default:
		return vendorServing
	}
}

// vendorGate stops this pod from claiming a vendor's chunks while the vendor is
// down, so that they wait with both sends unused. It also bounds the slots one
// vendor may hold. A nil gate admits everything.
type vendorGate struct {
	mu       sync.Mutex
	limit    int
	inFlight int
	failures int
	delay    time.Duration
	pausedAt time.Time
	retryAt  time.Time
	reason   vendorDown
}

// enter takes a slot. A paused vendor gets one probe at a time once its delay ends.
func (g *vendorGate) enter(now time.Time) bool {
	if g == nil {
		return true
	}
	g.mu.Lock()
	defer g.mu.Unlock()
	if g.inFlight >= g.limit || g.reason != vendorServing && (g.inFlight > 0 || now.Before(g.retryAt)) {
		return false
	}
	g.inFlight++
	return true
}

func (g *vendorGate) leave() {
	if g == nil {
		return
	}
	g.mu.Lock()
	defer g.mu.Unlock()
	g.inFlight--
}

// record counts a finished send. Calls that were already running when the pause
// began do not extend it.
func (g *vendorGate) record(now time.Time, down vendorDown) {
	if g == nil {
		return
	}
	g.mu.Lock()
	defer g.mu.Unlock()
	if down == vendorServing {
		g.failures, g.delay, g.reason = 0, 0, vendorServing
		return
	}
	g.failures++
	paused := g.reason != vendorServing
	if !paused && g.failures < vendorPauseAfter || paused && now.Before(g.retryAt) {
		return
	}
	if !paused {
		g.pausedAt = now
	}
	g.reason = down
	g.delay = min(max(2*g.delay, vendorPauseMin), vendorPauseMax)
	g.retryAt = now.Add(g.delay)
}

func (g *vendorGate) paused(now time.Time) (vendorDown, time.Duration) {
	g.mu.Lock()
	defer g.mu.Unlock()
	if g.reason == vendorServing {
		return vendorServing, 0
	}
	return g.reason, now.Sub(g.pausedAt)
}

// newVendorGates leaves each vendor at least one slot the other cannot take.
func newVendorGates(registry *prometheus.Registry, concurrency int) map[session.Route]*vendorGate {
	gates := make(map[session.Route]*vendorGate)
	for _, route := range []session.Route{session.Modulate, session.Soniox} {
		gate := &vendorGate{limit: max(1, concurrency-1)}
		gates[route] = gate
		for _, reason := range []vendorDown{vendorOutage, vendorCredentials, vendorBalance} {
			registry.MustRegister(prometheus.NewGaugeFunc(prometheus.GaugeOpts{
				Name: "omi_go_batch_vendor_paused",
				Help: "1 while this pod has stopped sending to a vendor that is down. An outage is retried until it ends; " +
					"credentials and balance need a person.",
				ConstLabels: prometheus.Labels{"route": string(route), "reason": string(reason)},
			}, func() float64 {
				if current, _ := gate.paused(time.Now()); current == reason {
					return 1
				}
				return 0
			}))
		}
		registry.MustRegister(prometheus.NewGaugeFunc(prometheus.GaugeOpts{
			Name:        "omi_go_batch_vendor_paused_seconds",
			Help:        "How long this pod's current pause of a vendor has lasted, or 0. A new pod starts from 0.",
			ConstLabels: prometheus.Labels{"route": string(route)},
		}, func() float64 {
			_, since := gate.paused(time.Now())
			return since.Seconds()
		}))
	}
	return gates
}
