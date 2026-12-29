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

func configureRecording(ctx context.Context, cfg config, store *sessionstore.Store, logger *slog.Logger) {
	if !cfg.recordingShadow {
		return
	}
	if !store.RecordingInstalled(ctx) {
		logger.Warn("recording migration unavailable, shadow disabled until restart")
		return
	}
	store.RecordingFailure = func() { logger.Warn("recording shadow publication failed") }
}

func (s *sessionRuntime) startSessionLoops(ctx context.Context, logger *slog.Logger, group *sync.WaitGroup) {
	s.startVendors(ctx, group)
	if s.store == nil {
		return
	}
	if s.store.RecordingFailure != nil {
		if s.sealer != nil {
			group.Go(func() { s.tick(ctx, logger, "recording_due", 30*time.Second, s.recordingDue) })
		}
		drain := &recordingfacts.Drain{Clock: clock.System{}, Docs: s.writer.Docs, Queue: s.gpu.queue, Store: s.store}
		group.Go(func() { s.tick(ctx, logger, "recording_facts", time.Second, drain.Pass) })
		group.Go(func() { s.tick(ctx, logger, "recording_gc", time.Minute, s.store.GCRecordingFacts) })
	}
}
