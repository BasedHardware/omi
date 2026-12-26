package main

import (
	"errors"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// statusPoll serves GET /v2/sync-local-files/bp_go_<64 hex> in pure Go: workerd's session
// status from Postgres and the shared poll counter in Redis. The unit reads no Firestore;
// the shell's deletion gate reads the marker once per poll.
func (b *batch) statusPoll() (apix.Unit, error) {
	if b.docs == nil {
		return synchttp.StatusPollDeclaration(), nil
	}
	stage, err := syncStage()
	if err != nil {
		return apix.Unit{}, err
	}
	if b.redis == nil || b.jobs == nil || b.audioPool == nil || b.metrics == nil {
		return apix.Unit{}, errors.New("synchttp-status-poll requires Redis and Postgres")
	}
	requests := prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_apid_sync_job_poll_requests_total",
		Help: "Sync job status polls past validation (Python omi_sync_job_poll_requests_total)."})
	throttled := prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_apid_sync_job_poll_throttled_total",
		Help: "Sync job status polls refused by the per-account poll counter (Python omi_sync_job_poll_throttled_total)."})
	// Python's admit_sync_job_poll records a fallback when the counter fails open.
	degraded := prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_apid_sync_job_poll_limiter_fallback_total",
		Help: "Sync job status polls let through because the per-account poll counter failed (fail open)."})
	for _, c := range []prometheus.Collector{requests, throttled, degraded} {
		if err := b.metrics.Register(c); err != nil {
			return apix.Unit{}, err
		}
	}
	return synchttp.StatusPollUnit(synchttp.Ports{
		Cache:         b.pollCache(stage),
		LegacyMissing: syncreceipts.LegacyMissing(b.redis, b.docs, stage),
		Processor:     syncreceipts.Lookup{Session: sessionStatus(b.jobs, sessionstore.New(b.audioPool, b.jobs))},
		Fallback:      func(string) { degraded.Inc() },
		Polled: func(refused bool) {
			requests.Inc()
			if refused {
				throttled.Inc()
			}
		},
	})
}
