package main

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/stagedtaskstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func mountStagedtasks(b *builder) (apix.Unit, error) {
	return stagedtasks.Unit(stagedtaskstore.New(b.Docs), b.Clock)
}
