package main

import (
	"os"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/heldwire"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (b *batch) heldCommit() (apix.Unit, error) {
	if b.docs != nil {
		if err := crypt.Check(os.Getenv("ENCRYPTION_SECRET")); err != nil {
			return apix.Unit{}, err
		}
	}
	return b.commitUnit(clock.System{}), nil
}

func (b *batch) commitUnit(now clock.Clock) apix.Unit {
	if b.docs == nil {
		return synchttp.HeldCommit("", nil)
	}
	stage := heldStage()
	codec := crypt.New(os.Getenv("ENCRYPTION_SECRET"))
	return heldwire.Commit(b.docs, b.redis, now, stage, codec)
}
