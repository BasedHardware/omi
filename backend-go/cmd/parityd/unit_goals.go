package main

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/goalstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func mountGoals(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	var cache goalstore.Invalidator
	if k.Redis != nil {
		tasks := actionitemstore.New(k.Docs, k.Redis, nil, k.Clock, actionitemstore.Config{})
		cache = tasks.Invalidator()
	}
	// Python consumes three UUIDs before the first request-generated ID.
	for range 3 {
		k.IDs.UUID()
	}
	unit, err := goals.Unit(goalstore.New(k.Docs, k.Clock, k.IDs.UUID, cache))
	if err != nil {
		return Mount{}, err
	}
	return k.Serve(unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}
