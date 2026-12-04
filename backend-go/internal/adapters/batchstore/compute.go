package batchstore

import (
	"context"
	"errors"
	"fmt"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func computeKind(unit batch.Unit) batch.Kind {
	if unit.Route == rules.Provider {
		return batch.KindProvider
	}
	switch unit.Priority {
	case rules.Fresh:
		return batch.KindComputeFresh
	case rules.Recent:
		return batch.KindComputeRecent
	case rules.Deep:
		return batch.KindComputeDeep
	}
	return ""
}

// LeasedUnit returns the immutable input for a current external compute claim.
func (s *Store) LeasedUnit(ctx context.Context, a queue.Admitting, lease batch.ExternalLease) (batch.Unit, error) {
	if err := a.Err(); err != nil {
		return batch.Unit{}, err
	}
	owner := ownerOf(lease.Key)
	if err := validOwner(a.Tenant(), owner); err != nil {
		return batch.Unit{}, err
	}
	var unit batch.Unit
	err := s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		var err error
		unit, err = leasedUnit(ctx, tx, lease)
		return err
	})
	return unit, err
}

// Grant seals the spend grant to this live claim and its immutable unit generation.
func (s *Store) Grant(ctx context.Context, a queue.Admitting, lease batch.ExternalLease, grant batch.ComputeGrant) error {
	if err := a.Err(); err != nil {
		return err
	}
	owner := ownerOf(lease.Key)
	if err := validOwner(a.Tenant(), owner); err != nil {
		return err
	}
	return s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		return saveGrant(ctx, tx, lease, grant)
	})
}

func saveGrant(ctx context.Context, tx pgx.Tx, lease batch.ExternalLease, grant batch.ComputeGrant) error {
	if _, err := leasedUnit(ctx, tx, lease); err != nil {
		return err
	}
	key := lease.Key
	tag, err := tx.Exec(ctx, `UPDATE batch_units SET grant_token=$4,compute_grant=$5
        WHERE uid=$1 AND engine_epoch=$2 AND unit_id=$3
        AND (grant_token IS DISTINCT FROM $4 OR compute_grant=$5::jsonb)
        AND EXISTS (SELECT 1 FROM queue_jobs WHERE uid=$1 AND job_key=$6
            AND lease_token=$4 AND state='leased' AND lease_until > clock_timestamp())`,
		key.OwnerID, key.Epoch, key.SegmentID, lease.Token, grant, lease.JobKey)
	if err != nil {
		return fmt.Errorf("bind batch compute grant: %w", err)
	}
	if tag.RowsAffected() == 0 {
		return queue.ErrLease
	}
	return nil
}

func leasedUnit(ctx context.Context, tx pgx.Tx, lease batch.ExternalLease) (batch.Unit, error) {
	var unit batch.Unit
	var kind string
	var capture float64
	key := lease.Key
	// Lock the queue claim until the grant commits. A revoke, settlement or renewal
	// cannot change the token after this observation and before the write.
	err := tx.QueryRow(ctx, `SELECT u.envelope,q.kind,u.capture_at_s FROM batch_units u
        JOIN batch_owners o USING (uid,engine_epoch)
        JOIN queue_jobs q ON q.uid=u.uid AND q.subject COLLATE "C"=u.unit_id
        WHERE u.uid=$1 AND u.engine_epoch=$2 AND u.unit_id=$3 AND u.state='pending'
        AND u.privacy_generation >= o.erased_generation AND q.job_key=$4
        AND q.lease_token=$5 AND q.attempts=$6 AND q.state='leased' AND NOT q.initializing
        AND q.lease_until > clock_timestamp() FOR UPDATE OF q`,
		key.OwnerID, key.Epoch, key.SegmentID, lease.JobKey, lease.Token, lease.Attempt).Scan(&unit, &kind, &capture)
	if errors.Is(err, pgx.ErrNoRows) {
		return batch.Unit{}, queue.ErrLease
	}
	if err != nil {
		return batch.Unit{}, fmt.Errorf("load batch compute claim: %w", err)
	}
	expected, err := batch.NewJob(batch.Job{
		Kind: computeKind(unit), OwnerID: key.OwnerID, Epoch: key.Epoch, SegmentID: key.SegmentID,
	})
	if err != nil || expected.Key != lease.JobKey || expected.Kind != kind || unit.Route != rules.Parakeet {
		return batch.Unit{}, queue.ErrLease
	}
	unit.Position.CaptureAt = capture
	if err := unitWriteFence(ctx, tx, key); err != nil {
		return batch.Unit{}, err
	}
	return unit, nil
}
