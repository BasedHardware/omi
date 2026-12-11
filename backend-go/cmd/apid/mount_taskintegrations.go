package main

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore/httpunit"
	"github.com/BasedHardware/omi/backend-go/internal/api/pilot"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func mountTaskintegrations(b *builder) (apix.Unit, error) {
	store := taskintegrationsstore.New(b.Docs, taskintegrationsstore.StagingSubjects{}, nil, b.Log)
	return httpunit.Unit(store, b.Clock, func(platform, hash string) string {
		return (pilot.Device{Platform: platform, Hash: hash}).ClientDeviceID()
	}), nil
}
