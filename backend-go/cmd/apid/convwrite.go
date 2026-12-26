package main

import (
	"context"
	"os"
	"strconv"
	"strings"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/livepoll"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (b *batch) convwrite() (apix.Unit, error) {
	cfg := b.conversationList
	if b.docs != nil {
		if cfg.Env == nil {
			cfg.Env = homeEnv(os.LookupEnv)
		}
		overrides := map[string]bool{}
		for name := range strings.SplitSeq(os.Getenv("OMI_RELIABILITY_EXPERIMENTS"), ",") {
			overrides[strings.TrimSpace(name)] = true
		}
		var gate syncreceipts.Gate
		if b.flags != nil {
			gate.Snapshot = b.flags.Snapshot
		}
		cfg.ExperimentEnabled = func(ctx context.Context, c apix.Call, key string) bool {
			return overrides["all"] || overrides[key] || gate.Enabled(ctx, c, key)
		}
	}
	var observe func(string, string, string, bool)
	if b.metrics != nil {
		counter := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_episode_endpoint_calls_total", Help: "Episode calls during v3 migration"}, []string{"endpoint", "app_channel", "app_version", "v3"})
		if err := b.metrics.Register(counter); err != nil {
			return apix.Unit{}, err
		}
		boundary := strings.TrimSpace(os.Getenv("CONVERSATIONS_V3_FIRST_APP_BUILD"))
		observe = func(endpoint, channel, build string, enabled bool) {
			counter.WithLabelValues(endpoint, channel, buildBucket(build, boundary), strconv.FormatBool(enabled)).Inc()
		}
	}
	return livepoll.Unit(b.docs, b.redis, clock.System{}, crypt.New(b.secret), cfg, observe), nil
}

func buildBucket(build, boundary string) string {
	first, e1 := strconv.ParseUint(boundary, 10, 64)
	v, e2 := strconv.ParseUint(build, 10, 64)
	if e1 != nil || e2 != nil || first == 0 || v == 0 {
		return "unknown"
	}
	if v >= first {
		return "v3_capable"
	}
	return "pre_v3"
}
