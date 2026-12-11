package main

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/supportadminstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The shared apid operator identity contract is still gated. Include its
// inventory in print mode and exercise the isolated shell through parityd.
func mountSupportadmin(b *builder) (apix.Unit, error) {
	ports, err := supportadminstore.StagingPorts(b.Docs, b.Redis, b.Clock)
	if err != nil {
		return apix.Unit{}, err
	}
	return supportadmin.Unit(supportadmin.Config{AdminConfigured: true}, ports), nil
}
