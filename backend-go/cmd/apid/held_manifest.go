package main

import (
	"context"
	"os"
	"strings"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (b *batch) heldManifest() (apix.Unit, error) {
	if b.docs == nil {
		return synchttp.HeldManifest("", nil, nil), nil
	}
	stage := strings.ToLower(strings.TrimSpace(os.Getenv("OMI_ENV_STAGE")))
	failures := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_held_replay_failures_total", Help: "Best-effort phone replay failures since the previous manifest"}, []string{"reason"})
	if err := b.metrics.Register(failures); err != nil {
		return apix.Unit{}, err
	}
	var reasons []prometheus.Counter
	for _, label := range []string{"empty", "invalid", "quarantined", "interrupted"} {
		reasons = append(reasons, failures.WithLabelValues(label))
	}
	read := func(ctx context.Context, c apix.Call, limit int, capture float64, segment string) ([]synchttp.HeldJob, error) {
		rows, err := b.docs.HeldManifest(ctx, c, stage, limit, capture, segment)
		if err != nil {
			return nil, err
		}
		jobs := make([]synchttp.HeldJob, len(rows))
		for i, row := range rows {
			jobs[i] = synchttp.HeldJob{ID: row.Path, Data: row.Fields}
		}
		return jobs, nil
	}
	return synchttp.HeldManifest(stage, read, func(i, n int) { reasons[i].Add(float64(n)) }), nil
}
