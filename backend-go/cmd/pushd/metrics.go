package main

import (
	"net/http"
	"strconv"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/collectors"
	"github.com/prometheus/client_golang/prometheus/promhttp"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Session close reasons. The set is closed and carries no identifiers.
const (
	reasonPeer           = "peer"
	reasonProtocol       = "protocol_error"
	reasonReceiveTimeout = "receive_timeout"
	reasonApplication    = "application_error"
	reasonDraining       = "draining"
	reasonAdmission      = "admission"
	reasonCapacity       = "capacity"
	reasonShutdown       = "shutdown"
	reasonFrameTooLarge  = "frame_too_large"
	reasonOwnerDeleting  = "owner_deleting"
)

type metrics struct {
	registry  *prometheus.Registry
	active    prometheus.Gauge
	sessions  *prometheus.CounterVec
	frames    *prometheus.CounterVec
	drops     *prometheus.CounterVec
	dropBytes *prometheus.CounterVec
	dispatch  *prometheus.CounterVec
	unported  *prometheus.CounterVec
	inflight  prometheus.Gauge
}

func newMetrics() *metrics {
	m := &metrics{
		registry: prometheus.NewRegistry(),
		active: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "omi_pushd_active_ws_connections", Help: "Open /v1/trigger/listen sockets.",
		}),
		sessions: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_pushd_sessions_total", Help: "Closed sockets by journey outcome and close reason.",
		}, []string{"outcome", "reason"}),
		frames: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_pushd_frames_total", Help: "Inbound frames by opcode; invalid frames count as invalid.",
		}, []string{"opcode"}),
		drops: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_pushd_queue_drops_total", Help: "Bounded queue drops, as pusher_queue_drops_total.",
		}, []string{"queue"}),
		dropBytes: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_pushd_queue_dropped_bytes_total", Help: "Bytes dropped by bounded queues.",
		}, []string{"queue"}),
		dispatch: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_pushd_dispatch_total", Help: "Port calls by destination and result.",
		}, []string{"sink", "result"}),
		unported: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_pushd_unported_sessions_total", Help: "Sessions that needed a capability pushd does not own.",
		}, []string{"capability"}),
		inflight: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "omi_pushd_finalizations_inflight", Help: "Process-scoped finalization tasks running.",
		}),
	}
	m.registry.MustRegister(m.active, m.sessions, m.frames, m.drops, m.dropBytes, m.dispatch, m.unported, m.inflight,
		collectors.NewGoCollector(), collectors.NewProcessCollector(collectors.ProcessCollectorOpts{}))
	for _, q := range []string{pushd.QueueTranscript, pushd.QueueSpeaker, pushd.QueueAudioBytes,
		pushd.QueueAppBuffer, pushd.QueueWebhookBuffer} {
		m.drops.WithLabelValues(q)
		m.dropBytes.WithLabelValues(q)
	}
	return m
}

// Dropped implements pushd.Observer.
func (m *metrics) Dropped(queue string, bytes int) {
	m.drops.WithLabelValues(queue).Inc()
	if bytes > 0 {
		m.dropBytes.WithLabelValues(queue).Add(float64(bytes))
	}
}

func (m *metrics) frame(op pushd.Opcode, valid bool) {
	if !valid {
		m.frames.WithLabelValues("invalid").Inc()
		return
	}
	m.frames.WithLabelValues(strconv.FormatUint(uint64(op), 10)).Inc()
}

func (m *metrics) dispatched(sink string, err error) {
	result := "ok"
	if err != nil {
		result = "error"
	}
	m.dispatch.WithLabelValues(sink, result).Inc()
}

func (m *metrics) handler() http.Handler {
	return promhttp.HandlerFor(m.registry, promhttp.HandlerOpts{})
}
