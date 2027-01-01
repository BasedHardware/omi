package main

import (
	"context"
	"errors"
	"log/slog"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

// maxRecovered bounds a typing mistake: about 3,600 pieces are left to rescue.
const maxRecovered = 5000

// recoverEvery paces the sends: at most 200 in 20 minutes.
const recoverEvery = 6 * time.Second

// recoverAgain is the wait before another try for the lock. A replica that failed or lost the
// lock reads the whole table again, so neither replica does that more than once in this time.
const recoverAgain = 15 * time.Minute

// chunkRecovery is GO_BATCH_CHUNK_RECOVERY: off, retry, count, or how many pieces may ever be sent.
type chunkRecovery struct {
	retry bool
	count bool
	limit int
}

func (r chunkRecovery) on() bool   { return r.retry || r.count || r.limit > 0 }
func (r chunkRecovery) walk() bool { return r.count || r.limit > 0 }

func readChunkRecovery(lookup lookupEnv) (chunkRecovery, error) {
	raw, _ := lookup("GO_BATCH_CHUNK_RECOVERY")
	switch raw {
	case "", "off":
		return chunkRecovery{}, nil
	case "retry":
		return chunkRecovery{retry: true}, nil
	case "count":
		return chunkRecovery{count: true}, nil
	}
	limit, err := strconv.Atoi(raw)
	if err != nil || limit < 1 || limit > maxRecovered {
		return chunkRecovery{}, errors.New("GO_BATCH_CHUNK_RECOVERY must be off, retry, count or 1 to 5000 pieces")
	}
	return chunkRecovery{limit: limit}, nil
}

// Use the lock connection itself for all recovery writes. Even a partitioned
// former leader cannot commit once another replica has acquired the lock.
func (s *sessionRuntime) recoverChunks(ctx context.Context, logger *slog.Logger) {
	l := &leader{dsn: s.ages.leader.dsn, recovery: true}
	defer l.Close(ctx)
	for ctx.Err() == nil {
		if l.Acquire(ctx) {
			err := recoverListed(ctx, logger, s.store, l, s.chunkRecovery, recoverEvery)
			if err == nil {
				// Retain the lock until shutdown so the standby doesn't repeat a finished walk.
				<-ctx.Done()
				return
			}
			logger.Warn("chunk recovery interrupted", "error", err)
			l.Close(ctx)
		}
		if err := pauseRecovery(ctx, recoverAgain); err != nil {
			return
		}
	}
}

func pauseRecovery(ctx context.Context, d time.Duration) error {
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-time.After(d):
		return nil
	}
}

// recoverListed collects the list once, then checks every piece on it (count) or sends
// from it until limit pieces were ever sent. It logs totals only.
func recoverListed(ctx context.Context, logger *slog.Logger, store *sessionstore.Store, l *leader, setting chunkRecovery, every time.Duration) error {
	var list sessionstore.Recovery
	for done := false; !done; {
		var err error
		if done, err = store.CollectRecovery(ctx, l.conn, &list); err != nil {
			return err
		}
		if err = pauseRecovery(ctx, 100*time.Millisecond); err != nil {
			return err
		}
	}
	logger.Info("chunk recovery listed", "pieces", len(list.Pieces), "sent_before", list.Sent)
	outcomes, expires := map[string]int{}, map[string]int{}
	people, recordings := map[string]bool{}, map[[2]string]bool{}
	seconds, sent := 0.0, list.Sent
	for i := range list.Pieces {
		if !setting.count && sent >= setting.limit {
			break
		}
		p := &list.Pieces[i]
		outcome, err := store.Recover(ctx, l.conn, p, !setting.count)
		if err != nil {
			return err
		}
		outcomes[string(outcome)]++
		if outcome != sessionstore.RecoverySent && outcome != sessionstore.RecoverySendable {
			continue
		}
		people[p.UID], recordings[[2]string{p.UID, p.SessionID}] = true, true
		seconds += p.Seconds
		expires[p.Copied.Add(14*24*time.Hour).UTC().Format(time.DateOnly)]++
		if outcome == sessionstore.RecoverySent {
			sent++
			if err = pauseRecovery(ctx, every); err != nil {
				return err
			}
		}
	}
	logger.Info("chunk recovery finished", "count", setting.count, "limit", setting.limit, "sent_ever", sent, "outcomes", outcomes,
		"people", len(people), "recordings", len(recordings), "audio_seconds", seconds, "copy_expires", expires)
	return nil
}
