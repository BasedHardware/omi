package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// deletedTimeReason is the word that Python's admission gives the worker for such a piece.
const deletedTimeReason = "privacy_blocked"

// deletedTimeRenewal is how long one copy may take.
const deletedTimeRenewal = 2 * time.Minute

// holdDeletedTime keeps sound waiting whose time its owner deleted. Off reads nothing.
func holdDeletedTime(ctx context.Context, cfg config, store *sessionstore.Store, deletions *docstore.DeletionReader, events docstore.DeletedTimeEvents) {
	if cfg.session.deletedTime {
		deletions.WatchDeletedTime(ctx, clock.System{}, events)
		store.DeletedTimes = deletions
	}
}

// newDeletedTimeEvents matches Python's metrics (backend/utils/observability/deleted_time.py).
// backend/deploy/monitoring/deleted-time.metric.json counts the log line.
func newDeletedTimeEvents(registry *prometheus.Registry) docstore.DeletedTimeEvents {
	verdicts := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_deleted_time_verdicts_total", Help: "Checks for accounts with a deleted time, by what the rule says."}, []string{"verdict"})
	accounts := prometheus.NewGauge(prometheus.GaugeOpts{Name: "omi_go_deleted_time_accounts", Help: "Accounts with a deleted time in the list this process holds."})
	registry.MustRegister(verdicts, accounts)
	return docstore.DeletedTimeEvents{
		Judged: func(verdict string) { verdicts.WithLabelValues(verdict).Inc() },
		Listed: func(n int) { accounts.Set(float64(n)) },
		Alarm: func(kind string, err error) {
			slog.Error("event=deleted_time_alarm kind="+kind, "exception_type", fmt.Sprintf("%T", err))
		},
	}
}

// startDeletedTimeCopies renews the copies while the setting is on.
func (s *sessionRuntime) startDeletedTimeCopies(ctx context.Context, logger *slog.Logger, group *sync.WaitGroup) {
	if s.store.DeletedTimes != nil {
		group.Go(func() { s.tick(ctx, logger, "deleted_time_copies", 5*time.Minute, s.renewDeletedTimeCopies) })
	}
}

// renewDeletedTimeCopies keeps the bucket's age rule away from sound that waits for a person.
func (s *sessionRuntime) renewDeletedTimeCopies(ctx context.Context) error {
	var failed error
	for _, uid := range s.store.DeletedTimes.DeletedTimeOwners() {
		err := s.gpu.queue.Tenant(ctx, uid, func(scope *queue.Scope) error { return s.gpu.renewCopies(ctx, scope.Admitting()) })
		if err != nil && !errors.Is(err, queue.ErrErased) {
			failed = errors.Join(failed, err)
		}
	}
	return failed
}

// renewCopies does what it can: one copy that fails keeps no other from being renewed, and is tried again in the next pass.
func (s sessionGPU) renewCopies(ctx context.Context, a queue.Admitting) error {
	var after session.Chunk
	var failed error
	for {
		chunks, err := s.store.WaitingCopies(ctx, a, after)
		if err != nil || len(chunks) == 0 {
			return errors.Join(failed, err)
		}
		// Advance on failures as well. Renewed copies change generation and leave this query.
		after = chunks[len(chunks)-1]
		for _, c := range chunks {
			work, cancel := context.WithTimeout(ctx, deletedTimeRenewal)
			ref, err := s.objects.Renew(work, a, c.Key, time.Now().Add(-sessionstore.DeletedTimeCopyAge))
			if err == nil && ref != c.Object {
				err = s.store.Replaced(ctx, a, c.Key, c.Object, ref)
			}
			cancel()
			if err != nil {
				// backend/deploy/monitoring/deleted-time.metric.json counts the line.
				s.logger.Error("event=deleted_time_alarm kind=not_renewed", "exception_type", fmt.Sprintf("%T", err))
				failed = errors.Join(failed, err)
			}
		}
	}
}

// withhold puts back the claimed chunks that may not be recognised, because of their owner or their time, and returns
// the others. A claim holds one session, so all of its leases have one owner. The claim is already saved, so the
// worker giving up on this pull must not end the check: the chunks would stay reserved with nobody on them.
func (s sessionGPU) withhold(ctx context.Context, packed []sessionstore.Lease) (going []sessionstore.Lease, err error) {
	ctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), serverTextCheckTimeout)
	defer cancel()
	err = s.queue.Tenant(ctx, packed[0].Chunk.UID, func(sc *queue.Scope) error {
		a := sc.Admitting()
		if cause := s.store.CheckServerText(ctx, a, "gpu"); cause != nil {
			return s.store.HoldGPU(ctx, a, packed, cause)
		}
		rest, waiting, cause := s.store.SplitDeletedTime(ctx, a, packed)
		if cause != nil {
			return s.store.HoldGPU(ctx, a, packed, cause)
		}
		if len(waiting) > 0 {
			if holdErr := s.store.HoldGPU(ctx, a, waiting, sessionstore.ErrDeletedTime); holdErr != nil {
				return holdErr
			}
		}
		going = rest
		return nil
	})
	return going, err
}

// refuseDeletedTime runs before a result is taken: its owner may have deleted this time while the worker had the chunk.
// The sound then waits as it is and the text goes, unless a legal hold keeps it or cannot be read.
func (s sessionGPU) refuseDeletedTime(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, result session.ObjectRef) error {
	err := s.store.CheckDeletedTime(ctx, a, key)
	if !errors.Is(err, sessionstore.ErrDeletedTime) {
		return err
	}
	if _, err = s.store.DeferAuthorizedGPU(ctx, a, key, token, sessionstore.DeletedTimePause); err != nil {
		return err
	}
	held, release, err := s.gate(ctx, a.Tenant())
	switch {
	case err != nil:
		s.logger.Warn("event=deleted_time_result outcome=kept reason=hold_unread", "exception_type", fmt.Sprintf("%T", err))
	case held:
		s.logger.Info("event=deleted_time_result outcome=kept reason=legal_hold")
	default:
		s.reportCleanup(s.objects.DeleteResult(ctx, a, key, result))
		s.reportCleanup(release(ctx))
	}
	return session.ErrLease
}
