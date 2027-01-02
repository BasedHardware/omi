package main

import (
	"log/slog"
	"os"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type recordingSealer struct{ pushdrecord.Store }

// newRecordingSealer returns nil when sealing is off. An invalid repair hold also stops sealing, because
// sealing without it could seal a held recording, so that case logs an error and holds a gauge at 1.
func newRecordingSealer(cfg config, docs *docstore.Store, registry *prometheus.Registry, logger *slog.Logger) *recordingSealer {
	invalidHold := prometheus.NewGauge(prometheus.GaugeOpts{
		Name: "omi_go_batch_record_repair_hold_invalid",
		Help: "1 while workerd seals no recordings because its record repair hold is invalid.",
	})
	registry.MustRegister(invalidHold)
	if !cfg.recordingSeal || !cfg.recordingShadow {
		return nil
	}
	held, err := pushdrecord.ParseRepairMembership(os.Getenv("RECORD_REPAIR_HOLD_REVISION"), os.Getenv("RECORD_REPAIR_HOLD_MANIFEST_JSON"))
	if err != nil {
		invalidHold.Set(1)
		logger.Error("recording seal stopped: restore the approved matching repair hold revision and manifest, then restart",
			"env", "RECORD_REPAIR_HOLD_REVISION,RECORD_REPAIR_HOLD_MANIFEST_JSON", "error", err)
		return nil
	}
	return &recordingSealer{pushdrecord.Store{Docs: docs, Clock: clock.System{}, Config: pushdrecord.Config{Held: held, Stage: cfg.identityStage, Codec: crypt.New(cfg.encryptionSecret)}}}
}
