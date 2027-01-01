package main

import (
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Rollback only stops new admissions. Worker registration and keyed recovery
// remain enabled while the same funded resolver is bound. There is no ambient
// production activation. Limit this first canary to five percent of owners.
func (b batchEnrichment) admit(owner string) bool {
	if b.resolve == nil || owner == "" || b.basisPoints <= 0 || b.basisPoints > 500 {
		return false
	}
	sum := sha256.Sum256([]byte("batch-session-summary:" + owner))
	bucket := uint64(binary.BigEndian.Uint32(sum[:4])) * 10000 >> 32
	return bucket < uint64(b.basisPoints)
}

func registerBatchCandidates(registry *prometheus.Registry) func(session.Session, map[string]any, map[string]any, time.Time, bool) {
	candidates := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_summary_sources_total",
		Help: "New session summary obligations by producer snapshot. Source candidates still require live account, funding and profile checks.",
	}, []string{"decision"})
	registry.MustRegister(candidates)
	return func(s session.Session, source, row map[string]any, now time.Time, routed bool) {
		decision := "other_route"
		token, validToken := row["task_token"].(string)
		version, validVersion := row["version"].(int64)
		if routed && validToken && validVersion && token != "" && version > 0 {
			wake := finalization.BatchWake{Session: s.ID, Revision: s.Revision, Token: token, Version: version}
			decision = finalizationdocs.BatchCandidate(row, source, wake, now)
		}
		candidates.WithLabelValues(decision).Inc()
	}
}

// Observe the final claim result once, outside the retried transaction.
// A recovered reservation is not a second admission or a second paid turn.
func registerBatchAdmission(registry *prometheus.Registry, runtime *sessionRuntime) {
	effective := prometheus.NewGauge(prometheus.GaugeOpts{
		Name: "omi_go_batch_summary_admission_basis_points",
		Help: "Effective owner cohort for new native batch summary jobs.",
	})
	registry.MustRegister(effective)
	if runtime == nil || runtime.nativeSummary == nil {
		return
	}
	b := runtime.nativeSummary
	if b.resolve != nil && b.basisPoints > 0 && b.basisPoints <= 500 {
		effective.Set(float64(b.basisPoints))
	}
	claims := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_summary_claims_total",
		Help: "Native batch summary delivery attempts by live claim decision.",
	}, []string{"decision"})
	registry.MustRegister(claims)
	b.observeClaim = func(recovering bool, err error) {
		claims.WithLabelValues(batchClaimDecision(recovering, err)).Inc()
	}
}

func batchClaimDecision(recovering bool, err error) string {
	switch {
	case err == nil && recovering:
		return "recovered"
	case err == nil:
		return "reserved"
	case errors.Is(err, finalization.ErrStale):
		return "stale"
	case errors.Is(err, finalization.ErrSourceChanged):
		return "fenced"
	}
	if _, ok := errors.AsType[*finalization.BatchNotDueError](err); ok {
		return "early"
	}
	if _, ok := errors.AsType[*finalizationdocs.SessionHandbackError](err); ok {
		return "python"
	}
	return "error"
}
