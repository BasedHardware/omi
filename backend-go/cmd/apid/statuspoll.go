package main

import (
	"encoding/json"
	"errors"
	"os"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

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
		if err = b.metrics.Register(c); err != nil {
			return apix.Unit{}, err
		}
	}
	retired := strings.ToLower(strings.TrimSpace(os.Getenv("SYNC_RETIRED_HANDLE_ACK_ENABLED")))
	reader := pollReader{verify: originalVerifier(), frames: b.pollFrames, skipPercent: statusSkipPercent(), SyncProcessor: syncreceipts.Lookup{Session: sessionStatus(b.jobs, sessionstore.New(b.audioPool, b.jobs))},
		docs: b.docs, redis: b.redis, stage: stage, release: b.releaseHint(stage),
		retired: slices.Contains([]string{"", "true", "yes", "on", "1", "enabled"}, retired),
		fence:   strings.ToLower(strings.TrimSpace(os.Getenv("SYNC_LEDGER_FENCE_MODE")))}
	return synchttp.StatusPollUnit(synchttp.Ports{
		Cache:            b.pollCache(stage),
		Clock:            clock.System{},
		StatusReadBudget: statusReadBudget(),
		Processor:        &reader,
		Fallback:         func(string) { degraded.Inc() },
		Polled: func(refused bool) {
			requests.Inc()
			if refused {
				throttled.Inc()
			}
		},
	})
}

// Python ships content-free polls at 100%. An invalid individual percentage
// turns the lever off, whereas an invalid config document uses the default.
func statusSkipPercent() int {
	var levers map[string]json.RawMessage
	if json.Unmarshal([]byte(os.Getenv("FIRESTORE_READ_LEVERS")), &levers) != nil || levers["bpp_status_skip"] == nil {
		return 100
	}
	var pct int
	if json.Unmarshal(levers["bpp_status_skip"], &pct) != nil || pct < 0 || pct > 100 {
		return 0
	}
	return pct
}

func statusReadBudget() time.Duration {
	seconds, err := strconv.ParseFloat(strings.TrimSpace(os.Getenv("SYNC_STATUS_READ_DEADLINE_SECONDS")), 64)
	if err != nil || !(seconds >= 0 && seconds < 30) {
		return 8 * time.Second
	}
	if seconds == 0 {
		return 0
	}
	return max(time.Nanosecond, time.Duration(seconds*float64(time.Second)))
}
