package main

import (
	"crypto/rand"
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) messagingProofs() (apix.Unit, error) {
	return integrationstail.ProofUnit(integrationsstore.ProofMinter(b.docs, clock.System{}, os.LookupEnv, rand.Reader)), nil
}
