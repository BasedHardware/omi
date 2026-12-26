package main

import (
	"os"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/userstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) harness() (apix.Unit, error) {
	stage := ""
	if b.docs != nil && b.primary.Emulator != "" {
		stage = strings.ToLower(strings.TrimSpace(os.Getenv("OMI_ENV_STAGE")))
	}
	return userstail.HarnessUnit(stage, userstailstore.Store{Docs: b.docs, Stage: stage, HarnessRoot: os.Getenv("OMI_HARNESS_STATE_ROOT")}, clock.System{}), nil
}
