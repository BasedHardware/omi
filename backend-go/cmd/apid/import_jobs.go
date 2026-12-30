package main

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (b *batch) importJobs() (apix.Unit, error) {
	return integrationstail.JobUnit(integrationstailstore.Store{Docs: b.docs}), nil
}
