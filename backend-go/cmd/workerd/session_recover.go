package main

import (
	"context"
	"log/slog"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

// Use the lock connection itself for all recovery writes. Even a partitioned
// former leader cannot commit once another replica has acquired the lock.
func (s *sessionRuntime) recoverChunks(ctx context.Context, logger *slog.Logger) {
	l := &leader{dsn: s.ages.leader.dsn, recovery: true}
	defer l.Close(ctx)
	for ctx.Err() == nil {
		if l.Acquire(ctx) {
			err := s.walkChunks(ctx, logger, l)
			if err == nil {
				// Retain the lock until shutdown so the standby doesn't repeat a finished walk.
				<-ctx.Done()
				return
			}
			logger.Warn("chunk recovery interrupted", "error", err)
			l.Close(ctx)
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(time.Minute):
		}
	}
}

func (s *sessionRuntime) walkChunks(ctx context.Context, logger *slog.Logger, l *leader) error {
	var walk sessionstore.RecoveryWalk
	budget := 0
	delay := time.Duration(0)
	for {
		if s.chunkRecovery == "on" && budget == 0 {
			// PHYSICS: the last commit of a prior leader (including an ambiguous
			// commit) could have just spent all 200 slots. Start every tenure cold.
			delay = 20 * time.Minute
			budget = 200
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(delay):
		}
		before := walk.Pieces
		done, err := s.store.ReopenInterrupted(ctx, l.conn, &walk, s.gpu.attemptCap(), budget)
		if err != nil {
			return err
		}
		if budget > 0 {
			budget -= walk.Pieces - before
		}
		if done {
			logger.Info("chunk recovery walk", "mode", s.chunkRecovery, "pieces", walk.Pieces, "left_out", walk.LeftOut, "people", walk.People(), "recordings", walk.Recordings(), "audio_seconds", walk.Seconds, "oldest_received_day", walk.Oldest)
			if s.chunkRecovery == "count" || (walk.Pieces == 0 && !walk.Skipped) {
				return nil
			}
			walk = sessionstore.RecoveryWalk{}
		}
		delay = 100 * time.Millisecond
	}
}
