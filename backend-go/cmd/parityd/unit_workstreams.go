package main

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/workstreamstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func mountWorkstreams(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	store := workstreamstore.New(k.Docs, k.Clock, func() (string, error) { return k.IDs.UUID(), nil }).WithAttention(workstreamstore.AttentionConfig{ExpireNonRetryable: true, AgeCutoff: 7 * 24 * time.Hour})
	return k.Serve(workstreams.Unit(workstreams.Ports{Focus: store, Attention: store, Events: store, Checkpoints: store, Artifacts: store, Workstreams: store}, k.Clock), apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}
