package main

import (
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdcustody"
)

func (m *metrics) registerCodec() {
	m.codecDecisions = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_audio_pcm_storage_total", Help: "New PCM representation attempts"}, []string{"result"})
	m.codecInput = prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_audio_pcm_storage_input_bytes_total", Help: "PCM bytes admitted to encoding attempts, including retries"})
	m.codecSaved = prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_audio_pcm_storage_saved_bytes_total", Help: "Bytes saved by verified encoding attempts"})
	m.codecSeconds = prometheus.NewHistogram(prometheus.HistogramOpts{Name: "omi_audio_pcm_storage_seconds", Help: "Optional PCM representation time before immutable custody commit, including fallback", Buckets: []float64{.005, .01, .025, .05, .1, .25, .5, 1, 2, 4, 5}})
	buckets := []float64{.005, .01, .05, .1, .25, .5, 1, 2}
	m.codecStages = prometheus.NewHistogramVec(prometheus.HistogramOpts{Name: "omi_audio_pcm_storage_stage_seconds", Help: "Wall time of one optional codec child that actually ran, by stage and child outcome", Buckets: buckets}, []string{"stage", "child_result"})
	m.codecOvershoot = prometheus.NewHistogramVec(prometheus.HistogramOpts{Name: "omi_audio_pcm_storage_stage_timeout_overshoot_seconds", Help: "Timed-out child wall time beyond its granted timeout, by stage", Buckets: buckets}, []string{"stage"})
	m.codecFallback = prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_fallback_total", Help: "Fallback / resilience transitions by component, path, reason, and outcome", ConstLabels: prometheus.Labels{"component": "audio_custody", "from_mode": "flac", "to_mode": "pcm16", "reason": "timeout", "outcome": "degraded"}})
	for _, result := range []string{"disabled", "ineligible", "busy", "deadline", "not_smaller", "encoder_error", "mismatch", "flac"} {
		m.codecDecisions.WithLabelValues(result)
	}
	for _, stage := range []string{"encode", "decode"} {
		m.codecOvershoot.WithLabelValues(stage)
		for _, outcome := range []string{"success", "timeout", "error"} {
			m.codecStages.WithLabelValues(stage, outcome)
		}
	}
	m.registry.MustRegister(m.codecDecisions, m.codecInput, m.codecSaved, m.codecSeconds, m.codecStages, m.codecOvershoot, m.codecFallback)
}

func (m *metrics) recordCodec(d pushdcustody.PCMDecision) {
	m.codecDecisions.WithLabelValues(d.Result).Inc()
	m.codecSeconds.Observe(d.Elapsed.Seconds())
	m.codecInput.Add(float64(d.Input))
	m.codecSaved.Add(float64(d.Saved))
	if d.Result == "deadline" {
		m.codecFallback.Inc()
	}
	for stage, info := range map[string]pushdcustody.PCMStage{"encode": d.Encode, "decode": d.Decode} {
		if info.Result != "" {
			m.codecStages.WithLabelValues(stage, info.Result).Observe(info.Elapsed.Seconds())
			if info.Result == "timeout" {
				m.codecOvershoot.WithLabelValues(stage).Observe(max(0, (info.Elapsed - info.Granted).Seconds()))
			}
		}
	}
}
