package main

import (
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) messagingLinks() (apix.Unit, error) {
	return integrationstail.LinksUnit(integrationstailstore.Store{Docs: b.docs}, integrationsstore.Unlinker(b.docs, clock.System{}, os.LookupEnv)), nil
}
