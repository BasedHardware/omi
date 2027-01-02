package main

import (
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type recordingSealer struct{ pushdrecord.Store }

func newRecordingSealer(cfg config, docs *docstore.Store) *recordingSealer {
	if !cfg.recordingSeal || !cfg.recordingShadow {
		return nil
	}
	held, err := pushdrecord.ParseRepairMembership(os.Getenv("RECORD_REPAIR_HOLD_REVISION"), os.Getenv("RECORD_REPAIR_HOLD_MANIFEST_JSON"))
	if err != nil {
		return nil
	}
	return &recordingSealer{pushdrecord.Store{Docs: docs, Clock: clock.System{}, Config: pushdrecord.Config{Held: held, Stage: cfg.identityStage, Codec: crypt.New(cfg.encryptionSecret)}}}
}
