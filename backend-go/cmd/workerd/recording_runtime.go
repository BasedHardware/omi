package main

import (
	"context"
	"log/slog"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/recordingfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func configureRecording(ctx context.Context, cfg config, store *sessionstore.Store, objects sessionstore.HeldCopier, logger *slog.Logger) {
	if !cfg.recordingReads && !cfg.allowanceColdline && !cfg.recordingShadow {
		return
	}
	if !store.RecordingInstalled(ctx) {
		logger.Warn("recording migration unavailable, reads, shadow and allowance copying disabled until restart")
		return
	}
	store.RecordingReads = cfg.recordingReads
	if cfg.allowanceColdline {
		store.HeldCopies = objects
	}
	if cfg.recordingShadow {
		store.RecordingFailure = func() { logger.Warn("recording shadow publication failed") }
	}
}

func (s *sessionRuntime) startSessionLoops(ctx context.Context, logger *slog.Logger, group *sync.WaitGroup) {
	s.startVendors(ctx, group)
	if s.store == nil {
		return
	}
	if s.store.RecordingFailure != nil {
		if s.sealer != nil {
			group.Go(func() { s.tick(ctx, logger, "recording_due", recordingDueInterval, s.recordingDue) })
		}
		drain := &recordingfacts.Drain{Clock: clock.System{}, Docs: s.writer.Docs, Queue: s.gpu.queue, Store: s.store}
		group.Go(func() { s.tick(ctx, logger, "recording_facts", time.Second, drain.Pass) })
		group.Go(func() { s.tick(ctx, logger, "recording_gc", time.Minute, s.store.GCRecordingFacts) })
	}
	if s.ages != nil && (s.store.RecordingFailure != nil || s.store.RecordingReads) {
		group.Go(func() {
			s.tick(ctx, logger, "recording_due_sample", recordingDueSampleInterval, s.ages.refreshRecordingDue)
		})
	}
	// Drain existing copies even after the writer is switched off.
	group.Go(func() {
		var cursor sessionprivacy.HeldCursor
		s.tick(ctx, logger, "held_cleanup", 2*time.Minute, func(ctx context.Context) error {
			return s.purger.store.PurgeHeld(ctx, &cursor, s.purger.eraser(), s.purger.objects.RemoveHeld)
		})
	})
	if s.store.HeldCopies != nil {
		group.Go(func() {
			var after sessionstore.HeldCursor
			s.tick(ctx, logger, "allowance_coldline", 2*time.Minute, func(ctx context.Context) error { return s.store.PreserveHeld(ctx, &after, s.store.HeldCopies) })
		})
	}
}
