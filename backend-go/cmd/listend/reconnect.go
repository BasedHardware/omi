package main

import (
	"hash/maphash"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

var reconnectPattern = regexp.MustCompile(`^v=1;g=([01]);c=(peer|busy|error|silence);q=([0-9]{1,7});b=[01];n=([0-9]{1,3});w=([0-9]{1,7});k=([0-9]{1,7});d=([0-9]{1,7})$`)

type reconnectReport struct {
	group, cause string
	estimate     float64
	failures     int
}

func parseReconnect(headers http.Header) *reconnectReport {
	values := headers.Values("X-Omi-Reconnect")
	if len(values) != 1 || len(values[0]) > 96 {
		return nil
	}
	m := reconnectPattern.FindStringSubmatch(values[0])
	if m == nil || (m[1] == "0" && m[2] == "silence") {
		return nil
	}
	var ms [5]int
	for i, v := range m[3:] {
		n, err := strconv.Atoi(v)
		if err != nil || n > 3600000 {
			return nil
		}
		ms[i] = n
	}
	// Failed dial time is already included in wait. The final dial is still underway.
	return &reconnectReport{m[1], m[2], float64(ms[0]+ms[2]+ms[3]) / 1000, ms[1]}
}

type audioStamp struct {
	key uint64
	at  time.Time
}

type reconnectMetrics struct {
	gap              *prometheus.HistogramVec
	closes, failures *prometheus.CounterVec
	// Per-process salted recording fingerprints only. Collisions evict to
	// the client estimate. Never retain a token, uid or recording string.
	seed   maphash.Seed
	mu     sync.Mutex
	recent [4096]audioStamp
}

func newReconnectMetrics(reg *prometheus.Registry) *reconnectMetrics {
	m := &reconnectMetrics{
		seed:     maphash.MakeSeed(),
		gap:      prometheus.NewHistogramVec(prometheus.HistogramOpts{Name: "omi_listend_reconnect_seconds", Help: "Same-pod last to first binary audio, or client last frame to dial start estimate.", Buckets: []float64{5, 15, 24, 30, 40, 60, 120}}, []string{"group", "os", "cause", "basis"}),
		closes:   prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_listend_silence_close_total", Help: "Phone silence closes by age of last inbound audio."}, []string{"group", "age"}),
		failures: prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_listend_reconnect_failed_tries_total", Help: "Failed attempts before a reconnect with audio."}, []string{"group", "os", "cause"}),
	}
	reg.MustRegister(m.gap, m.closes, m.failures)
	return m
}

type observedPhone struct {
	listen.Socket
	metrics *reconnectMetrics
	wall    clock.Clock
	os      string
	key     uint64
	report  *reconnectReport
	last    time.Time
	ended   bool
}

func (s *server) observePhone(r *http.Request, socket listen.Socket) listen.Socket {
	os := strings.ToLower(r.Header.Get("X-App-Platform"))
	if s.reconnect == nil || (os != "ios" && os != "android") {
		return socket
	}
	p := &observedPhone{Socket: socket, metrics: s.reconnect, wall: s.wall, os: os, report: parseReconnect(r.Header)}
	id := r.URL.Query().Get("client_conversation_id")
	if id != "" && len(id) <= 128 {
		if sub, ok := firebaseauth.ExtractUnverifiedSubject(bearer(r.Header.Get("Authorization"))); ok {
			p.key = maphash.String(s.reconnect.seed, sub+"\x00"+id)
		}
	}
	return p
}

func (p *observedPhone) Receive(session listen.Session) (listen.Message, *rules.Peer) {
	msg, peer := p.Socket.Receive(session)
	if peer != nil {
		p.finish(peer.Code)
	} else if !msg.Text && len(msg.Data) > 0 {
		p.audio(p.wall.Now())
	}
	return msg, peer
}

func (p *observedPhone) audio(now time.Time) {
	if p.last.IsZero() {
		m := p.metrics
		var previous time.Time
		if p.key != 0 {
			m.mu.Lock()
			slot := &m.recent[p.key%uint64(len(m.recent))]
			if slot.key == p.key {
				previous = slot.at
				*slot = audioStamp{}
			}
			m.mu.Unlock()
		}
		if r := p.report; r != nil {
			seconds, basis := r.estimate, "client"
			if elapsed := now.Sub(previous); !previous.IsZero() && elapsed >= 0 && elapsed <= time.Hour {
				seconds, basis = elapsed.Seconds(), "audio"
			}
			m.gap.WithLabelValues(r.group, p.os, r.cause, basis).Observe(seconds)
			m.failures.WithLabelValues(r.group, p.os, r.cause).Add(float64(r.failures))
		}
	}
	p.last = now
}

func (p *observedPhone) finish(code uint16) {
	if p.ended {
		return
	}
	p.ended = true
	m := p.metrics
	if p.key != 0 && !p.last.IsZero() {
		m.mu.Lock()
		m.recent[p.key%uint64(len(m.recent))] = audioStamp{p.key, p.last}
		m.mu.Unlock()
	}
	// Only treatment arms the timer and sends this private close code.
	if code == 4024 {
		age := "over15"
		elapsed := p.wall.Now().Sub(p.last)
		switch {
		case p.last.IsZero():
			age = "none"
		case elapsed < 5*time.Second:
			age = "under5"
		case elapsed <= 15*time.Second:
			age = "5to15"
		}
		m.closes.WithLabelValues("1", age).Inc()
	}
}
