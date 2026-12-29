package main

import (
	"context"
	"log/slog"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/recordingfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func configureRecording(ctx context.Context, cfg config, store *sessionstore.Store, objects sessionstore.HeldCopier, logger *slog.Logger) {
	if !cfg.allowanceColdline && !cfg.recordingShadow {
		return
	}
	if !store.RecordingInstalled(ctx) {
		logger.Warn("recording migration unavailable, shadow and allowance copying disabled until restart")
		return
	}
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
		drain := &recordingfacts.Drain{Clock: clock.System{}, Docs: s.writer.Docs, Queue: s.gpu.queue, Store: s.store}
		group.Go(func() { s.tick(ctx, logger, "recording_facts", time.Second, drain.Pass) })
		group.Go(func() { s.tick(ctx, logger, "recording_gc", time.Minute, s.store.GCRecordingFacts) })
	}
	if s.store.HeldCopies != nil || s.store.RecordingFailure != nil {
		group.Go(func() {
			var after sessionstore.HeldCursor
			s.tick(ctx, logger, "allowance_coldline", time.Second, func(ctx context.Context) error { return s.store.PreserveHeld(ctx, &after, s.store.HeldCopies) })
		})
	}
}
