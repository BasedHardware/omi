package main

import (
	"net/http"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// This is a partition of successful client upgrades, independent of LEP1.
// A candidate satisfies the local handshake only. No remote authorization,
// policy read or session allocation is performed to classify a proxy socket.
type socketClass uint8

const (
	candidate socketClass = iota
	customSTT
	unsupported
	noReceipt
	invalidMobile
	invalidSubject
	webListen
	liveWords
	directBatch
	classCount
)

var classNames = [classCount]string{"candidate", "custom_stt", "unsupported", "no_receipt", "mobile_shape", "subject", "web", "live_words", "direct_batch"}

func proxyClass(r *http.Request, token string) socketClass {
	switch r.URL.Path {
	case "/v4/web/listen":
		return webListen
	case "/v4/live-words":
		return liveWords
	}
	q, ok := directQuery(r)
	if q.CustomSTT {
		return customSTT
	}
	if !ok {
		return unsupported
	}
	params := r.URL.Query()
	if params.Get("audio_custody") != "1" || params.Get("capture_receipts") != "1" {
		return noReceipt
	}
	// Never use an unverified subject to authorize or label anything.
	sub, parsed := firebaseauth.ExtractUnverifiedSubject(token)
	if requested := params.Get("uid"); !parsed || requested != "" && requested != sub {
		return invalidSubject
	}
	req, ok := mobileRequest(sub, r)
	if !ok || !req.ValidHandshake() {
		return invalidMobile
	}
	return candidate
}

// Integrate occupancy at every transition and scrape. Long-running sockets
// contribute before they close. No session IDs, per-socket timers or maps.
type occupancy struct {
	mu      sync.Mutex
	wall    clock.Clock
	last    time.Time
	active  int
	seconds float64
	starts  prometheus.Counter
}

func (o *occupancy) sample(delta int) float64 {
	o.mu.Lock()
	defer o.mu.Unlock()
	now := o.wall.Now()
	if o.active > 0 && now.After(o.last) {
		o.seconds += float64(o.active) * now.Sub(o.last).Seconds()
	}
	o.last = now
	o.active += delta
	return o.seconds
}

func (o *occupancy) begin() func() {
	o.starts.Inc()
	o.sample(1)
	return func() { o.sample(-1) }
}

func (s *server) track(mode string, class socketClass) func() {
	active := s.active.WithLabelValues(mode)
	active.Inc()
	end := s.census[class].begin()
	return func() {
		end()
		active.Dec()
	}
}

func (s *server) directAvailable() bool {
	return s.directPercent > 0 && s.prepareBatch != nil && s.verifier != nil && s.model != nil
}

func (s *server) registerCensus(registry *prometheus.Registry) {
	for i, name := range classNames {
		labels := prometheus.Labels{"class": name}
		o := &s.census[i]
		o.wall = s.wall
		o.starts = prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_listend_socket_starts_total", Help: "Successful client WebSocket upgrades by local handshake class.", ConstLabels: labels})
		registry.MustRegister(o.starts, prometheus.NewCounterFunc(prometheus.CounterOpts{Name: "omi_listend_socket_seconds_total", Help: "Elapsed socket seconds including currently connected clients, by local handshake class.", ConstLabels: labels}, func() float64 { return o.sample(0) }))
	}
	s.active.WithLabelValues("direct_batch").Set(0)
	registry.MustRegister(
		prometheus.NewGaugeFunc(prometheus.GaugeOpts{Name: "omi_listend_direct_percent", Help: "Configured percent of owners considered for direct admission."}, func() float64 { return s.directPercent }),
		prometheus.NewGaugeFunc(prometheus.GaugeOpts{Name: "omi_listend_direct_ready", Help: "One when direct admission is enabled and local adapters are installed."}, func() float64 {
			if s.directAvailable() && !s.draining.Load() {
				return 1
			}
			return 0
		}),
	)
}
