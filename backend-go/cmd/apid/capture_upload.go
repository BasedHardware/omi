package main

import (
	"errors"
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) captureUpload() (apix.Unit, error) {
	if b.docs == nil {
		return synchttp.CaptureUploadUnit(synchttp.Ports{}, nil, nil), nil
	}
	if b.mode != ModeRoutes && os.Getenv("FIRESTORE_EMULATOR_HOST") == "" {
		return apix.Unit{}, errors.New("capture upload needs the production sync intake")
	}
	if b.flags == nil || b.redis == nil || b.receiptPacks == nil {
		return apix.Unit{}, errors.New("capture upload needs flags, Redis and private storage")
	}
	stage, err := syncStage()
	if err != nil {
		return apix.Unit{}, err
	}
	return synchttp.CaptureUploadUnit(synchttp.Ports{Cache: b.pollCache(stage), Clock: clock.System{}}, b.receiptPacks.Recover, submitCapture), nil
}
