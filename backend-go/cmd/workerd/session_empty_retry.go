package main

import (
	"context"
	"errors"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func newEmptyRetries(registry *prometheus.Registry) *prometheus.CounterVec {
	c := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_native_empty_retries_total",
		Help: "Committed wordless native recording parts withheld after GPU retries. Positive means an earlier failed attempt on the same copy reported speech. Unknown includes unmeasured attempts and true silence.",
	}, []string{"route", "prior"})
	for _, prior := range []string{"positive", "unknown"} {
		c.WithLabelValues("gpu", prior)
	}
	registry.MustRegister(c)
	return c
}

func (s sessionGPU) commitGPU(ctx context.Context, a queue.Admitting, chunk session.Chunk, token string, wire *batch.ResultReceipt, result session.Result, receipt *batch.SettlementReceipt) error {
	key, ref := chunk.Key, session.ObjectRef(wire.Object)
	var err error
	result.Paid = true
	result.GPUHeard = result.SpeechDetectedNoText || (wire.SpeechSeconds != nil && *wire.SpeechSeconds >= firstEmptySeconds) || (wire.VAD != nil && wire.VAD.SpeechSamples >= firstEmptySeconds*16000)
	var retry string
	receipt.Changed, retry, err = s.store.SettleWithRetry(ctx, a, key, token, result)
	if err != nil {
		return err
	}
	if !receipt.Changed {
		return nil
	}
	receipt.Disposition = rules.ComputeReady
	if retry != "" {
		if retry != "first" && s.emptyRetries != nil {
			s.emptyRetries.WithLabelValues(string(chunk.Route), retry).Inc()
		}
		// Only the empty result is disposable. Privacy purges and the source
		// object's existing retention policy still apply.
		s.reportCleanup(s.objects.DeleteResult(ctx, a, key, ref))
		return nil
	}
	s.cohere.served(ctx, chunk)
	s.reportCleanup(errors.Join(s.releaseStaged(ctx, a, chunk), s.objects.DeleteResult(ctx, a, key, ref)))
	return nil
}
