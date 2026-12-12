package main

import (
	"crypto/rand"
	"encoding/binary"
	"encoding/hex"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// entropy is the process's randomness: crypto/rand for ids and for jitter.
type entropy struct{}

// UUID returns a random version-4 UUID in canonical text form.
func (entropy) UUID() string {
	var b [16]byte
	if _, err := rand.Read(b[:]); err != nil {
		return ""
	}
	b[6] = b[6]&0x0f | 0x40
	b[8] = b[8]&0x3f | 0x80
	text := hex.EncodeToString(b[:])
	return text[:8] + "-" + text[8:12] + "-" + text[12:16] + "-" + text[16:20] + "-" + text[20:]
}

// Jitter returns a random number in [0, 1).
func (entropy) Jitter() float64 {
	var b [8]byte
	if _, err := rand.Read(b[:]); err != nil {
		return 0
	}
	return float64(binary.BigEndian.Uint64(b[:])>>11) / (1 << 53)
}

// observer counts the unit's outcomes. Every label value comes from a closed set.
type observer struct {
	closeErrors prometheus.Counter
	outcomes    *prometheus.CounterVec
	ledger      *prometheus.CounterVec
}

func newObserver(registry prometheus.Registerer) (*observer, error) {
	o := &observer{
		closeErrors: prometheus.NewCounter(prometheus.CounterOpts{
			Name: "omi_gatewayd_provider_close_errors_total", Help: "Provider response bodies that failed to close.",
		}),
		outcomes: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_gatewayd_requests_total", Help: "Finished gateway requests by route and reason.",
		}, []string{"route", "reason"}),
		ledger: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_gatewayd_ledger_attempts_total", Help: "Provider attempts by what became of their ledger record.",
		}, []string{"delivery"}),
	}
	for _, collector := range []prometheus.Collector{o.outcomes, o.ledger, o.closeErrors} {
		if err := registry.Register(collector); err != nil {
			return nil, err
		}
	}
	return o, nil
}

func (o *observer) Outcome(route string, reason apix.Reason) {
	o.outcomes.WithLabelValues(route, string(reason)).Inc()
}

func (o *observer) Ledger(delivery gateway.Delivery, attempts int) {
	o.ledger.WithLabelValues(string(delivery)).Add(float64(attempts))
}
