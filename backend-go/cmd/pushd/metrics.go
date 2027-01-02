package main

import (
	"crypto/subtle"
	"net/http"
	"strconv"
	"strings"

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
	// reasonCustody: a private-cloud window's storage outcome is unknown, or the owner's
	// deletion fence refused it; the socket closes 1011 and its token stays held.
	reasonCustody = "custody"
)

type metrics struct {
	closeRefused                                     *prometheus.CounterVec
	closeFull, closeExpired                          prometheus.Counter
	closeLate                                        prometheus.Gauge
	replayConflicts                                  prometheus.Counter
	codecDecisions                                   *prometheus.CounterVec
	codecInput, codecSaved, codecFallback            prometheus.Counter
	codecSeconds                                     prometheus.Histogram
	codecStages, codecOvershoot                      *prometheus.HistogramVec
	journeyAccepted, journeyFailed                   prometheus.Counter
	journeyTerminal                                  *prometheus.CounterVec
	journeyLatency                                   *prometheus.HistogramVec
	httpRequests                                     *prometheus.CounterVec
	httpResponse                                     prometheus.Histogram
	queueDrops, queueBytes, debtWrites, sealRefusals *prometheus.CounterVec
	workDuration                                     *prometheus.HistogramVec
	workStalls                                       *prometheus.CounterVec
	stalled                                          *prometheus.GaugeVec
	auth, socketFrames, socketClosed                 *prometheus.CounterVec
	pythonActive                                     prometheus.Gauge
	registry                                         *prometheus.Registry
	ready, draining                                  prometheus.Gauge
	active                                           prometheus.Gauge
	sessions                                         *prometheus.CounterVec
	frames                                           *prometheus.CounterVec
	drops                                            *prometheus.CounterVec
	dropBytes                                        *prometheus.CounterVec
	dispatch                                         *prometheus.CounterVec
	unported                                         *prometheus.CounterVec
	finalizationRequests                             *prometheus.CounterVec

	settingsReads        *prometheus.CounterVec
	firestoreReads       *prometheus.CounterVec
	firestoreWrites      *prometheus.CounterVec
	portSeconds          *prometheus.HistogramVec
	webhookDeliveries    *prometheus.CounterVec
	webhookAttempts      *prometheus.CounterVec
	fcmNotifications     *prometheus.CounterVec
	fcmDevices           *prometheus.CounterVec
	speakerLearningTasks *prometheus.CounterVec

	pcmInflight, pcmLimit, lastRisk                     prometheus.Gauge
	audioCommitted                                      prometheus.Counter
	pcmRefused, audioFailed, prevented, barrierFailures *prometheus.CounterVec
	custodyWindows                                      *prometheus.CounterVec
	unreceiptedSessions                                 *prometheus.CounterVec
	custodyTokens                                       *prometheus.CounterVec
	custodySeals                                        *prometheus.CounterVec
	custodyDrains                                       *prometheus.CounterVec
	custodyAbandons                                     *prometheus.CounterVec
	custodyDrainsRetained                               prometheus.Gauge
	custodyDebt                                         *prometheus.CounterVec
	// custodyRecoveryRefused counts late frames on a pre-policy record that pushdrecord
	// refused before any write (D4): a non-zero count halts ramp advancement.
	custodyRecoveryRefused prometheus.Counter
}

func newMetrics() *metrics {
	m := &metrics{
		registry: prometheus.NewRegistry(),
		ready:    prometheus.NewGauge(prometheus.GaugeOpts{Name: "pusher_ready", Help: "1 = serving new traffic, 0 = draining"}),
		draining: prometheus.NewGauge(prometheus.GaugeOpts{Name: "pusher_drain_in_progress", Help: "1 = drain initiated, readiness closed"}),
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
			Name: "omi_pushd_unported_sessions_total", Help: "Sessions, or webhook notifications, that needed a capability pushd does not own.",
		}, []string{"capability"}),
		finalizationRequests: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_pushd_finalization_requests_total", Help: "External close notices and unexpected legacy finalization requests.",
		}, []string{"route", "byok"}),
		settingsReads: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_pushd_settings_reads_total", Help: "Per-socket settings reads by result (ok, redis_error, firestore_error, error).",
		}, []string{"result"}),
		firestoreReads: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_pushd_firestore_reads_total",
			Help: "Firestore reads by operation: settings lookup and count calls; FCM token documents read (fcm_lookup, fcm_not_found, fcm_query).",
		}, []string{"op"}),
		firestoreWrites: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_pushd_firestore_writes_total", Help: "Committed Firestore writes by operation (fcm_delete).",
		}, []string{"op"}),
		portSeconds: prometheus.NewHistogramVec(prometheus.HistogramOpts{
			Name: "omi_pushd_port_seconds", Help: "Production adapter call latency by port and result.",
			Buckets: []float64{.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10, 30, 60},
		}, []string{"port", "result"}),
		webhookDeliveries: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_pushd_dev_webhook_deliveries_total", Help: "Developer webhook deliveries by webhook and outcome.",
		}, []string{"webhook", "outcome"}),
		webhookAttempts: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_pushd_dev_webhook_attempts_total",
			Help: "Developer webhook HTTP attempts by status class, transport or unsafe target, and Redis bookkeeping errors.",
		}, []string{"webhook", "result"}),
		fcmNotifications: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_pushd_fcm_notifications_total", Help: "send_notification calls by outcome (pushdfcm.Outcome).",
		}, []string{"outcome"}),
		speakerLearningTasks: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_pushd_speaker_learning_tasks_total", Help: "Speaker learning task scheduling outcomes.",
		}, []string{"kind", "outcome"}),
		fcmDevices: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_pushd_fcm_device_sends_total", Help: "FCM device sends by final firebase_admin platform code, or OK.",
		}, []string{"code"}),
	}
	m.ready.Set(1)
	m.registry.MustRegister(m.ready, m.draining, m.active, m.sessions, m.frames, m.drops, m.dropBytes, m.dispatch, m.unported, m.finalizationRequests,
		m.settingsReads, m.firestoreReads, m.firestoreWrites, m.portSeconds, m.webhookDeliveries, m.webhookAttempts, m.fcmNotifications, m.fcmDevices, m.speakerLearningTasks,
		collectors.NewGoCollector(), collectors.NewProcessCollector(collectors.ProcessCollectorOpts{}))
	m.registerSocketMetrics()
	m.registerJourney()
	m.registerWorkMetrics()
	m.registerStoragePCM()
	m.registerCodec()
	m.registerCustody()
	for _, q := range []string{pushd.QueueTranscript, pushd.QueueSpeaker, pushd.QueueAudioBytes,
		pushd.QueueAppBuffer, pushd.QueueWebhookBuffer} {
		m.drops.WithLabelValues(q)
		m.dropBytes.WithLabelValues(q)
	}
	for _, route := range []string{"external", "unexpected"} {
		for _, byok := range []string{"false", "true"} {
			m.finalizationRequests.WithLabelValues(route, byok)
		}
	}
	return m
}

// registerCustody adds the private-cloud custody metrics (custody_session.go,
// drain_registry.go). Every label is a closed set.
func (m *metrics) registerCustody() {
	m.registerCloseAdmission()
	m.unreceiptedSessions = prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_live_audio_unreceipted_sessions_total",
		Help: "Live audio sessions ending with audio without a stored receipt",
	}, []string{"reason", "bucket_mode"})
	for _, reason := range []string{"deletion_gate", "write_error", "overlap", "other"} {
		for _, mode := range []string{"private", "regional", "unknown"} {
			m.unreceiptedSessions.WithLabelValues(reason, mode)
		}
	}
	m.custodyWindows = prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_pushd_custody_windows_total",
		Help: "Private-cloud windows by outcome: committed, deleted, fenced, unresolved, refused.",
	}, []string{"outcome"})
	m.custodyTokens = prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_pushd_custody_token_calls_total",
		Help: "Producer-token calls by operation (begin, renew, clear, seal, mark_failed, abandon, late_append) and result.",
	}, []string{"op", "result"})
	m.custodySeals = prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_pushd_custody_seals_total", Help: "seal_record_audio results: sealed or the refusal reason.",
	}, []string{"outcome"})
	m.custodyDrains = prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_pushd_custody_drains_total",
		Help: "Closed private-cloud sockets by drain outcome: retained, completed, cancelled, capacity, held, fenced, unsettled.",
	}, []string{"outcome"})
	m.custodyAbandons = prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_pushd_custody_abandons_total",
		Help: "Settled sockets' abandon runs by outcome: abandoned, cancelled, overflow, queue_expired.",
	}, []string{"outcome"})
	m.custodyDrainsRetained = prometheus.NewGauge(prometheus.GaugeOpts{
		Name: "omi_pushd_custody_drains_retained", Help: "Closed sockets whose custody drain the process retains (cap 64).",
	})
	m.custodyDebt = prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_pushd_custody_projection_debt_total",
		Help: "Projection debt markers by result: marked (per conversation), error or fenced (per Mark call).",
	}, []string{"result"})
	m.custodyRecoveryRefused = prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_pushd_custody_recovery_refused_total",
		Help: "Late frames on a pre-policy record refused before any write: Python's admission_fallback has no Go port.",
	})
	m.registry.MustRegister(m.unreceiptedSessions, m.custodyWindows, m.custodyTokens, m.custodySeals, m.custodyDrains, m.custodyAbandons,
		m.custodyDrainsRetained, m.custodyDebt, m.custodyRecoveryRefused)
}

// Dropped implements pushd.Observer.
func (m *metrics) Dropped(queue string, bytes int) {
	m.queueDrops.WithLabelValues(queue).Inc()
	m.drops.WithLabelValues(queue).Inc()
	if bytes > 0 {
		m.queueBytes.WithLabelValues(queue).Add(float64(bytes))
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

func (m *metrics) recordFinalizationRequest(p pushd.Process) {
	route := "unexpected"
	if p.External {
		route = "external"
	}
	m.finalizationRequests.WithLabelValues(route, strconv.FormatBool(p.HasBYOK)).Inc()
}

func (m *metrics) dispatched(sink string, err error) {
	result := "ok"
	if err != nil {
		result = "error"
	}
	m.dispatch.WithLabelValues(sink, result).Inc()
}

// firestoreRead counts one Firestore read call; op is docstore's closed operation name.
func (m *metrics) firestoreRead(op string) {
	m.firestoreReads.WithLabelValues(op).Inc()
}

func (m *metrics) handler(cfg config) http.Handler {
	if cfg.mode == modeShadow && cfg.metricsSecret == "" {
		return promhttp.HandlerFor(m.registry, promhttp.HandlerOpts{})
	}
	expose := promhttp.HandlerFor(m.registry, promhttp.HandlerOpts{DisableCompression: true})
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		scheme, token, _ := strings.Cut(r.Header.Get("Authorization"), " ")
		if cfg.metricsSecret == "" || !strings.EqualFold(scheme, "bearer") || subtle.ConstantTimeCompare([]byte(strings.TrimSpace(token)), []byte(cfg.metricsSecret)) != 1 {
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusUnauthorized)
			if _, err := w.Write([]byte(`{"detail":"Unauthorized"}`)); err != nil {
				return
			}
			return
		}
		r = r.Clone(r.Context())
		r.Header.Del("Accept")
		expose.ServeHTTP(textScrape{w}, r)
	})
}

// Python always emits the Prometheus 0.0.4 text media type.
type textScrape struct{ http.ResponseWriter }

func (w textScrape) Write(p []byte) (int, error) {
	w.Header().Set("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
	return w.ResponseWriter.Write(p)
}
