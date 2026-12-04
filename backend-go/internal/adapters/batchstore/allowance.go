package batchstore

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// AllowanceTransition reports a durable change, in capture order.
type AllowanceTransition struct {
	SegmentID string
	State     rules.UnitState
}

// SettleAllowance expires elapsed custody and admits units under the current
// funded generation. A zero grant only expires custody. The caller supplies
// its trusted clock and observes entitlement on the queue before passing a
// grant. The locked generation makes stale grants harmless on retry.
func (s *Store) SettleAllowance(ctx context.Context, a queue.Admitting, owner batch.Owner, grant int64, now time.Time) ([]AllowanceTransition, error) {
	if err := liveAdmission(a, owner); err != nil {
		return nil, err
	}
	if grant < 0 || now.IsZero() {
		return nil, ErrScope
	}
	var transitions []AllowanceTransition
	err := s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		release, err := currentAllowanceGrant(ctx, tx, owner.ID, grant)
		if err != nil {
			return err
		}
		units, err := allowanceCandidates(ctx, tx, owner, release, now)
		if err != nil {
			return err
		}
		transitions, err = s.transitionAllowance(ctx, tx, owner, units, now)
		return err
	})
	if err != nil {
		return nil, err
	}
	return transitions, nil
}

func currentAllowanceGrant(ctx context.Context, tx pgx.Tx, owner string, grant int64) (bool, error) {
	if grant == 0 {
		return false, nil
	}
	var release bool
	err := tx.QueryRow(ctx, `SELECT entitlement_generation=$2 AND entitlement_check_at IS NULL
		FROM queue_tenants WHERE uid=$1 FOR NO KEY UPDATE`, owner, grant).Scan(&release)
	return release, err
}

func allowanceCandidates(ctx context.Context, tx pgx.Tx, owner batch.Owner, release bool, now time.Time) ([]batch.Unit, error) {
	rows, err := tx.Query(ctx, `SELECT u.envelope FROM batch_units u JOIN batch_uploads i USING(uid,engine_epoch,upload_id)
		WHERE u.uid=$1 AND u.engine_epoch=$2 AND i.state='admitted' AND u.state='held' AND u.reason=$3
		AND ($4 OR (u.envelope->>'CustodyDeadline')::timestamptz <= $5)
		ORDER BY u.capture_at_s,u.unit_id`, owner.ID, owner.Epoch, rules.AllowanceHold, release, now)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowTo[batch.Unit])
}

func (s *Store) transitionAllowance(ctx context.Context, tx pgx.Tx, owner batch.Owner, units []batch.Unit, now time.Time) ([]AllowanceTransition, error) {
	transitions := make([]AllowanceTransition, 0, len(units))
	jobs := make([]queue.NewJob, 0, len(units))
	for _, unit := range units {
		if err := unitWriteFence(ctx, tx, unit.Key); errors.Is(err, queue.ErrErased) {
			continue
		} else if err != nil {
			return nil, err
		}
		state := rules.ExpiredUnfunded
		if now.Before(unit.CustodyDeadline) {
			state = rules.Pending
			job, err := batch.NewJob(batch.Job{
				Kind: computeKind(unit), OwnerID: owner.ID, Epoch: owner.Epoch, SegmentID: unit.Key.SegmentID,
				UploadID: unit.UploadID, CustodyDeadline: unit.CustodyDeadline,
				AudioDuration: max(time.Nanosecond, time.Duration(unit.DurationSeconds*float64(time.Second))),
			})
			if err != nil {
				return nil, err
			}
			jobs = append(jobs, job)
		}
		_, err := tx.Exec(ctx, `UPDATE batch_units SET state=$4
			WHERE uid=$1 AND engine_epoch=$2 AND unit_id=$3`, owner.ID, owner.Epoch, unit.Key.SegmentID, state)
		if err != nil {
			return nil, err
		}
		transitions = append(transitions, AllowanceTransition{unit.Key.SegmentID, state})
	}
	if len(jobs) == 0 {
		return transitions, nil
	}
	if s.queue == nil {
		return nil, ErrQueueWiring
	}
	return transitions, s.queue.EnqueueBatchTx(ctx, tx, owner.ID, jobs)
}
