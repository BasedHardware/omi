package main

import (
	"context"
	"errors"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	retentionSeedBatch = 32
	// A scan that reaches the end waits this long before starting over.
	retentionSeedIdle = time.Minute
	// A recording whose conversation is missing or deleted is not read again
	// before this. The privacy purge of a deleted conversation deletes it.
	retentionSeedPark = 10 * time.Minute
)

// retentionSeeder gives recordings admitted by a worker that predates
// retention rows the row their admission would have created. Only the
// summary ticker calls it. A restart scans from the beginning.
type retentionSeeder struct {
	after  sessionstore.UnseededRecording
	next   time.Time
	parked map[sessionstore.UnseededRecording]time.Time
}

func (s *sessionRuntime) seedRetention(ctx context.Context, now time.Time) error {
	seeder := &s.seeder
	if now.Before(seeder.next) {
		return nil
	}
	targets, err := s.store.UnseededRecordings(ctx, seeder.after, retentionSeedBatch)
	if err != nil {
		return err
	}
	if len(targets) < retentionSeedBatch {
		seeder.after, seeder.next = sessionstore.UnseededRecording{}, now.Add(retentionSeedIdle)
	} else {
		seeder.after = targets[len(targets)-1]
	}
	maps.DeleteFunc(seeder.parked, func(_ sessionstore.UnseededRecording, until time.Time) bool {
		return !now.Before(until)
	})
	var passErr error
	for _, target := range targets {
		if _, parked := seeder.parked[target]; parked {
			continue
		}
		work, cancel := context.WithTimeout(ctx, 4*time.Second)
		seed, err := s.store.SeedRecording(work, target.UID, target.ID)
		cancel()
		outcome := ""
		switch {
		case errors.Is(err, session.ErrDeleted):
			if seeder.parked == nil {
				seeder.parked = map[sessionstore.UnseededRecording]time.Time{}
			}
			seeder.parked[target] = now.Add(retentionSeedPark)
			outcome = "refused"
		case errors.Is(err, queue.ErrErased):
		case err != nil:
			outcome = "error"
			passErr = errors.Join(passErr, err)
		case seed == sessionstore.SeedOpen:
			outcome = "open"
		case seed == sessionstore.SeedBlocked:
			outcome = "blocked"
		}
		if outcome != "" && s.steps != nil {
			s.steps.WithLabelValues("retention_seed", outcome).Inc()
		}
	}
	return passErr
}
