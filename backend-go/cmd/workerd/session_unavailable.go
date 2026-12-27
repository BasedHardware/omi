package main

import (
	"context"
	"errors"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Enable only after all readers, including rollback builds, understand the notice.
func unavailableCopies(cfg sessionConfig, objects batchobjects.SessionObjects) sessionstore.CopyLookup {
	if !cfg.finishUnavailable {
		return nil
	}
	return batchobjects.FinishCopies{SessionObjects: objects}
}

func (s *sessionRuntime) repairRecording(ctx context.Context, a queue.Admitting, target sessionstore.PublicationTarget) (err error) {
	id, err := s.store.RepairFinish(ctx, a, target.ID, s.records.writer)
	if err != nil || id == "" || s.finishCopies == nil || s.purger.gate == nil {
		return err
	}
	held, release, err := s.purger.gate(ctx, target.UID)
	if errors.Is(err, docstore.ErrEraseGateBusy) {
		return queue.ErrDeferred
	}
	if err != nil || held {
		return err
	}
	defer func() {
		cleanup, cancel := context.WithTimeout(context.WithoutCancel(ctx), time.Second)
		defer cancel()
		err = errors.Join(err, release(cleanup))
	}()
	t := sessionstore.FinishTarget{UID: target.UID, ID: target.ID, Conversation: id}
	outcome, err := s.store.ReportUnavailable(ctx, a, t, time.Now().UTC(), s.records.writer, s.finishCopies)
	if outcome != "" && s.finishChecks != nil {
		s.finishChecks.WithLabelValues(outcome).Inc()
	}
	return err
}

func newFinishChecks(registry *prometheus.Registry) *prometheus.CounterVec {
	c := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_finish_copy_checks_total", Help: "Outcomes of recording inspections for a missing transcript. Excludes ineligible recordings and skipped retries."}, []string{"outcome"})
	for _, outcome := range []string{"copies_present", "copy_missing", "busy", "changed", "too_large", "backoff", "error"} {
		c.WithLabelValues(outcome)
	}
	registry.MustRegister(c)
	return c
}
