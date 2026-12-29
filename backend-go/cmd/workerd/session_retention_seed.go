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
	retentionSeedBatch = 500
	// Once nothing is left, only a rollback to an older worker can add work,
	// so the listing query, which has no index of its own, runs rarely.
	retentionSeedIdle = 10 * time.Minute
	// A recording whose conversation is missing or deleted is not read again
	// before this. The privacy purge of a deleted conversation deletes it.
	retentionSeedPark = 10 * time.Minute
)

// retentionSeeder gives recordings admitted by a worker that predates
// retention rows the row their admission would have created. Its own ticker
// calls it, so a large backlog never delays summaries. Seeded recordings
// leave the list, so each pass starts again at the newest, and recordings an
// old pod admits during a roll come first. Only a page that seeds nothing
// moves the cursor past itself.
type retentionSeeder struct {
	after  *sessionstore.UnseededRecording
	next   time.Time
	parked map[[2]string]time.Time
}

func (s *sessionRuntime) retentionPass(ctx context.Context) error {
	return s.seedRetention(ctx, time.Now())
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
	maps.DeleteFunc(seeder.parked, func(_ [2]string, until time.Time) bool { return !now.Before(until) })
	var passErr error
	progress := false
	for _, target := range targets {
		if ctx.Err() != nil {
			return ctx.Err()
		}
		key := [2]string{target.UID, target.ID}
		if _, parked := seeder.parked[key]; parked {
			continue
		}
		work, cancel := context.WithTimeout(ctx, 4*time.Second)
		seed, err := s.store.SeedRecording(work, target.UID, target.ID)
		cancel()
		outcome := ""
		switch {
		case errors.Is(err, session.ErrDeleted):
			if seeder.parked == nil {
				seeder.parked = map[[2]string]time.Time{}
			}
			seeder.parked[key] = now.Add(retentionSeedPark)
			outcome = "refused"
		case errors.Is(err, queue.ErrErased):
		case err != nil:
			outcome = "error"
			passErr = errors.Join(passErr, err)
		case seed == sessionstore.SeedOpen:
			outcome, progress = "open", true
		case seed == sessionstore.SeedBlocked:
			outcome, progress = "blocked", true
		}
		if outcome != "" && s.steps != nil {
			s.steps.WithLabelValues("retention_seed", outcome).Inc()
		}
	}
	switch {
	case len(targets) < retentionSeedBatch && (seeder.after == nil || !progress):
		wait := retentionSeedIdle
		if passErr != nil {
			wait = time.Minute
		}
		seeder.after, seeder.next = nil, now.Add(wait)
	case progress:
		seeder.after = nil
	default:
		seeder.after = &targets[len(targets)-1]
	}
	return passErr
}
