package main

import (
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

func registerDeletionMetrics(reg *prometheus.Registry, gpu *sessionGPU, privacy *sessionprivacy.Store) {
	checks := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_session_vendor_deletion_checks_total", Help: "Deletion checks by boundary and outcome, including discarded provider replies."}, []string{"stage", "outcome"})
	phases := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_session_deletion_phases_total", Help: "Deletion lookup phases by boundary and whether the operation returned an error.",
	}, []string{"stage", "phase", "result"})
	seconds := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_session_deletion_phase_seconds_total", Help: "Elapsed time in deletion lookup phases, including failed operations.",
	}, []string{"stage", "phase"})
	over := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_session_vendor_deletion_over_budget_total", Help: "Initial deletion lookups that reached their own deadline before the final policy check.",
	}, []string{"stage"})
	rechecks := prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_session_vendor_reply_rechecks_total", Help: "Additional deletion checks while holding the same vendor reply.",
	})
	resent := prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_session_vendor_paid_chunk_uploads_total", Help: "Completed audio request writes for chunks already marked paid at claim.",
	})
	reg.MustRegister(checks, phases, seconds, over, rechecks, resent)
	gpu.countReread = rechecks.Inc
	gpu.countResend = resent.Inc
	budgets := make(map[sessionstore.VendorStage]prometheus.Counter)
	for _, stage := range []sessionstore.VendorStage{sessionstore.BeforeGrant, sessionstore.BeforeSonioxPost, sessionstore.AfterReply} {
		budgets[stage] = over.WithLabelValues(string(stage))
	}
	record := func(stage, phase string, elapsed time.Duration, failed bool) {
		result := "ok"
		if failed {
			result = "error"
		}
		phases.WithLabelValues(stage, phase, result).Inc()
		seconds.WithLabelValues(stage, phase).Add(elapsed.Seconds())
	}
	query := func(stage string, q pg.QueryTiming) {
		if q.Started.IsZero() {
			return
		}
		if q.Acquired.IsZero() {
			record(stage, "acquire", q.Finished.Sub(q.Started), true)
			return
		}
		record(stage, "acquire", q.Acquired.Sub(q.Started), false)
		record(stage, "sql", q.Finished.Sub(q.Acquired), q.Failed)
	}
	privacy.ObservePublication = func(q pg.QueryTiming) { query("publish", q) }
	gpu.store.ObserveDeletion = func(stage sessionstore.VendorStage, outcome string, timing sessionstore.DeletionTiming) {
		budget := budgets[stage]
		if budget == nil {
			return
		}
		label := string(stage)
		checks.WithLabelValues(label, outcome).Inc()
		query(label, timing.Query)
		if !timing.ReadStarted.IsZero() {
			record(label, "firestore", timing.ReadFinished.Sub(timing.ReadStarted), timing.ReadFailed)
		}
		if timing.OverBudget {
			budget.Inc()
		}
	}
}
