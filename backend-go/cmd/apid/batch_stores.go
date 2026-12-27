package main

import (
	"context"
	"errors"
	"log/slog"
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/deletionmarkercache"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/edgestore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (b *batch) openMarkers() error {
	var err error
	if b.docs != nil {
		// APID_DELETION_MARKER_CACHE=off is the rollback: one Firestore read per gated request.
		markerRedis := b.redis
		if os.Getenv("APID_DELETION_MARKER_CACHE") == "off" {
			markerRedis = nil
		}
		// The same TTL pin as Python's: an apid entry never outlives Python's own.
		ttl := deletionmarkercache.TTLSeconds(os.LookupEnv("FSR_DELETION_NEGATIVE_TTL_SECONDS"))
		if b.markers, err = deletionmarkercache.New(b.docs, markerRedis, b.primary.Project, b.primary.Database, ttl, clock.System{}, b.metrics); err != nil {
			return err
		}
	}
	return nil
}

func (b *batch) openFlags(ctx context.Context, emulator string, receipts bool) error {
	var err error
	cfg := edgestore.FlagsConfig{Redis: b.redis, VersionKey: edgestore.FlagsVersionKey}
	fp := os.Getenv("OMI_FLAGS_FIRESTORE_PROJECT")
	// receipt_long_poll is decided per account by the flag store; without one every account
	// would silently read off.
	if receipts && fp == "" {
		return errors.New("OMI_FLAGS_FIRESTORE_PROJECT required for synchttp-receipts-wait")
	}
	if fp != "" {
		if emulator != "" && !demoProject.MatchString(fp) {
			return errors.New("require demo flag project for emulation")
		}
		b.flagDocs, err = docstore.Open(ctx, docstore.Config{Project: fp, Database: os.Getenv("OMI_FLAGS_FIRESTORE_DATABASE"), Emulator: emulator})
		if err != nil {
			return errors.New("cannot open flag store")
		}
		cfg.Docs = b.flagDocs
	}
	b.flags = edgestore.NewFlags(cfg, clock.System{}, slog.Default())
	return nil
}
