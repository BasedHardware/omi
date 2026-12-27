package supportadminstore

import (
	"log/slog"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
)

// NewFairMetrics registers only the stages and transitions known to Python.
func NewFairMetrics(reg prometheus.Registerer) (func(supportadmin.FairObservation), error) {
	dwell := prometheus.NewGaugeVec(prometheus.GaugeOpts{
		Name: "omi_fair_use_stage_dwell_seconds",
		Help: "Dwell of the last authoritative fair-use row read per stage; legacy rows use last violation or update time.",
	}, []string{"stage"})
	decay := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_fair_use_stage_decay_total", Help: "Persisted fair-use stage expiry transitions.",
	}, []string{"from_stage", "to_stage"})
	fallback := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_fallback_total", Help: "Fallback / resilience transitions by component, path, reason, and outcome",
	}, []string{"component", "from_mode", "to_mode", "reason", "outcome"})
	for _, collector := range []prometheus.Collector{dwell, decay, fallback} {
		if err := reg.Register(collector); err != nil {
			return nil, err
		}
	}
	stages := map[string]prometheus.Gauge{}
	next := map[string]string{"restrict": "throttle", "throttle": "warning", "warning": "none"}
	stages["none"] = dwell.WithLabelValues("none")
	for from, to := range next {
		stages[from] = dwell.WithLabelValues(from)
		decay.WithLabelValues(from, to)
	}
	return func(o supportadmin.FairObservation) {
		if g := stages[o.From]; g != nil && o.HasDwell {
			g.Set(o.DwellSeconds)
		}
		if o.To == "" || next[o.From] != o.To {
			return
		}
		if o.Decay {
			decay.WithLabelValues(o.From, o.To).Inc()
		}
		if o.Malformed {
			fallback.WithLabelValues("other", o.From, o.To, "malformed_doc", "recovered").Inc()
			slog.Warn("omi_fallback_event", "component", "other", "from", o.From, "to", o.To, "reason", "malformed_doc", "outcome", "recovered")
		}
	}, nil
}
