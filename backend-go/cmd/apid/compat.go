package main

import (
	"os"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/cmd/apid/livepoll"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/convwritestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/compat"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (b *batch) compat() (apix.Unit, error) {
	if b.docs == nil {
		return compat.Unit(nil, nil), nil
	}
	episodes := convwritestore.Episodes{Polls: livepoll.New(b.docs, b.redis, clock.System{}, crypt.New(b.secret), os.LookupEnv, b.observeDamage), FirstBuild: os.Getenv("CONVERSATIONS_V3_FIRST_APP_BUILD")}
	if b.metrics != nil {
		calls := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_episode_endpoint_calls_total", Help: "Episode calls during v3 migration"}, []string{"endpoint", "app_channel", "app_version", "v3"})
		if err := b.metrics.Register(calls); err != nil {
			return apix.Unit{}, err
		}
		episodes.Observe = func(endpoint, channel, version, v3 string) {
			calls.WithLabelValues(endpoint, channel, version, v3).Inc()
		}
	}
	return compat.Unit(episodes, b), nil
}
