package main

import (
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func (m *metrics) registerSocketMetrics() {
	m.httpRequests = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_pusher_http_requests_total", Help: "Pusher application HTTP responses and upgrade handshakes by status class"}, []string{"status_class"})
	m.httpResponse = prometheus.NewHistogram(prometheus.HistogramOpts{Name: "omi_pusher_http_response_seconds", Help: "Pusher time to successful HTTP response headers or WebSocket upgrade", Buckets: []float64{.005, .01, .025, .05, .075, .1, .15, .25, .5, 1, 2, 5, 10, 30}})
	m.replayConflicts = prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_audio_timeline_replay_conflicts_total", Help: "v2 audio frames dropped because an already-accepted range holds different bytes"})
	m.registry.MustRegister(m.httpRequests, m.httpResponse, m.replayConflicts)
	for _, status := range []string{"1xx", "2xx", "3xx", "4xx", "5xx"} {
		m.httpRequests.WithLabelValues(status)
	}
	m.auth = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_pusher_trigger_auth_total", Help: "Pusher trigger-stream handshakes by shared-secret outcome"}, []string{"outcome"})
	m.socketFrames = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "pusher_socket_frames_total", Help: "Frames actually received by socket age"}, []string{"kind", "age_bucket"})
	m.socketClosed = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "pusher_socket_closed_total", Help: "Handler exits, including drain, by socket age and received frame class"}, []string{"reason", "age_bucket", "frames_seen"})
	m.pythonActive = prometheus.NewGauge(prometheus.GaugeOpts{Name: "pusher_active_ws_connections", Help: "Number of currently active WebSocket connections in pusher"})
	m.registry.MustRegister(m.auth, m.socketFrames, m.socketClosed, m.pythonActive)
	for _, outcome := range []string{"unknown", "verified", "unverified_no_header", "unverified_no_secret", "rejected_mismatch", "rejected_no_header", "rejected_no_secret"} {
		m.auth.WithLabelValues(outcome)
	}
	for _, age := range []string{"<5m", "5m_to_30m", "30m_plus"} {
		for _, kind := range []string{"heartbeat", "audio", "control", "invalid"} {
			m.socketFrames.WithLabelValues(kind, age)
		}
		for _, reason := range []string{reasonPeer, reasonReceiveTimeout, "queue_wait_timeout", reasonApplication, "cancelled", reasonProtocol, "rejected"} {
			for _, seen := range []string{"none", "control_only", "audio"} {
				m.socketClosed.WithLabelValues(reason, age, seen)
			}
		}
	}
}

func (c *connection) ageBucket() string {
	age := time.Since(c.started)
	if age < 5*time.Minute {
		return "<5m"
	}
	if age < 30*time.Minute {
		return "5m_to_30m"
	}
	return "30m_plus"
}

// Python observes the header before parsing the body.
func (c *connection) observeFrame(op pushd.Opcode) {
	kind := "invalid"
	switch op {
	case pushd.OpHeartbeat:
		kind = "heartbeat"
	case pushd.OpAudio:
		kind = "audio"
		c.seen = "audio"
	case pushd.OpTranscript, pushd.OpConversationID, pushd.OpProcess, pushd.OpSpeakerSample:
		kind = "control"
	case pushd.OpAudioCustodyAck, pushd.OpAudioTimelineAck, pushd.OpFinalizationResult, pushd.OpRecordCloseResult:
	}
	if c.seen == "none" {
		c.seen = "control_only"
	}
	c.srv.m.socketFrames.WithLabelValues(kind, c.ageBucket()).Inc()
}

func (c *connection) observeClose() {
	_, reason := c.terminal()
	switch reason {
	case reasonPeer, reasonProtocol, reasonApplication, reasonReceiveTimeout:
	case reasonShutdown:
		reason = reasonPeer
	case "":
		reason = "rejected"
	default:
		reason = reasonApplication
	}
	c.srv.m.socketClosed.WithLabelValues(reason, c.ageBucket(), c.seen).Inc()
}

func (m *metrics) registerWorkMetrics() {
	m.queueDrops = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "pusher_queue_drops_total", Help: "Pusher queue items dropped by bounded queue name"}, []string{"queue"})
	m.queueBytes = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "pusher_queue_dropped_bytes_total", Help: "Pusher queue bytes dropped by bounded queue name"}, []string{"queue"})
	m.debtWrites = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_pusher_projection_debt_total", Help: "Best-effort projection marker handoffs"}, []string{"outcome"})
	m.sealRefusals = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_pusher_record_seal_refused_total", Help: "Record audio seals refused by persisted custody state"}, []string{"reason"})
	m.workDuration = prometheus.NewHistogramVec(prometheus.HistogramOpts{Name: "pusher_receive_work_duration_seconds", Help: "Receive work duration on completion or cancellation", Buckets: []float64{.5, 1, 5, 30, 60, 300, 600, 3600}}, []string{"stage"})
	m.workStalls = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "pusher_receive_work_stalls_total", Help: "Receive work waits crossing 300 seconds"}, []string{"stage"})
	m.stalled = prometheus.NewGaugeVec(prometheus.GaugeOpts{Name: "pusher_receive_work_stalled_handlers", Help: "Current receive work waits beyond 300 seconds"}, []string{"stage"})
	m.registry.MustRegister(m.queueDrops, m.queueBytes, m.debtWrites, m.sealRefusals, m.workDuration, m.workStalls, m.stalled)
	for _, q := range []string{pushd.QueueTranscript, pushd.QueueSpeaker, pushd.QueueAudioBytes, pushd.QueueAppBuffer, pushd.QueueWebhookBuffer, "private_cloud", "private_cloud_buffer", "private_cloud_pending"} {
		m.queueDrops.WithLabelValues(q)
	}
	for _, reason := range []string{"repair_hold", "producer_pending", "upload_failed", "not_batch_owner", "deleted"} {
		m.sealRefusals.WithLabelValues(reason)
	}
	for _, stage := range []string{"record_begin", "custody_commit", "drain"} {
		m.workDuration.WithLabelValues(stage)
		m.workStalls.WithLabelValues(stage)
		m.stalled.WithLabelValues(stage)
	}
}

// Count a crossing even when completion beats the overdue timer callback.
func (m *metrics) observeWork(stage string) func() {
	const threshold = 300 * time.Second
	start := time.Now()
	crossed := make(chan struct{})
	timer := time.AfterFunc(threshold, func() {
		m.workStalls.WithLabelValues(stage).Inc()
		m.stalled.WithLabelValues(stage).Inc()
		close(crossed)
	})
	return func() {
		elapsed := time.Since(start)
		if !timer.Stop() {
			<-crossed
			m.stalled.WithLabelValues(stage).Dec()
		} else if elapsed >= threshold {
			m.workStalls.WithLabelValues(stage).Inc()
		}
		m.workDuration.WithLabelValues(stage).Observe(elapsed.Seconds())
	}
}

func (m *metrics) registerJourney() {
	session := prometheus.Labels{"journey": "pusher_session"}
	m.journeyAccepted = prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_journey_accepted_total", Help: "Accepted real-traffic product journeys by closed journey name", ConstLabels: session,
	})
	m.journeyTerminal = prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_journey_terminal_total", Help: "Terminal real-traffic product journey outcomes by closed journey and outcome names", ConstLabels: session,
	}, []string{"outcome"})
	m.journeyFailed = prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_journey_failure_reason_total", Help: "Failed real-traffic product journey terminals by closed journey name and closed failure reason",
		ConstLabels: prometheus.Labels{"journey": "pusher_session", "reason": "unknown"},
	})
	m.journeyLatency = prometheus.NewHistogramVec(prometheus.HistogramOpts{
		Name: "omi_journey_latency_seconds", Help: "Elapsed time from accepted real-traffic journey to terminal outcome", ConstLabels: session,
		Buckets: []float64{.5, 1, 2.5, 5, 10, 30, 60, 300, 3600, 21600},
	}, []string{"outcome"})
	for _, outcome := range []string{"success", "failure", "cancelled", "stale"} {
		m.journeyTerminal.WithLabelValues(outcome)
		m.journeyLatency.WithLabelValues(outcome)
	}
	m.registry.MustRegister(m.journeyAccepted, m.journeyTerminal, m.journeyLatency, m.journeyFailed)
}

func (c *connection) finishSession(outcome, reason string) {
	m := c.srv.m
	m.sessions.WithLabelValues(outcome, reason).Inc()
	if c.mirror != nil {
		return
	}
	m.journeyTerminal.WithLabelValues(outcome).Inc()
	m.journeyLatency.WithLabelValues(outcome).Observe(time.Since(c.started).Seconds())
	if outcome == "failure" {
		m.journeyFailed.Inc()
	}
}
