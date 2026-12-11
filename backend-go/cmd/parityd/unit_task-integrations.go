package main

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore/httpunit"
	"github.com/BasedHardware/omi/backend-go/internal/api/pilot"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

var _ unitFactory = mountTaskintegrations

func mountTaskintegrations(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	// The parity corpus seeds peer read fixtures. Candidate writes are exercised
	// against the owning port contract in the Slice 1 adapter tests.
	store := taskintegrationsstore.New(k.Docs, taskintegrationsstore.StagingSubjects{}, nil, k.Log)
	unit := httpunit.Unit(store, k.Clock, func(platform, hash string) string {
		return (pilot.Device{Platform: platform, Hash: hash}).ClientDeviceID()
	})
	return k.Serve(unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}
