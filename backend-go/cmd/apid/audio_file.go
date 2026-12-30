package main

import (
	"errors"
	"os"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/playbackwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (b *batch) audioFile() (apix.Unit, error) {
	if b.docs == nil {
		return synchttp.AudioFileUnit(synchttp.FilePorts{}), nil
	}
	stage, err := syncStage()
	if err != nil {
		return apix.Unit{}, err
	}
	secret := os.Getenv("ENCRYPTION_SECRET")
	if b.primary.Emulator == "" {
		if err = crypt.Check(secret); err != nil {
			return apix.Unit{}, err
		}
		if opusdec.Version() == "" {
			return apix.Unit{}, errors.New("audio download requires libopus")
		}
	}
	return synchttp.AudioFileUnit(playbackwire.File(b.playback, stage, secret, os.Getenv)), nil
}
