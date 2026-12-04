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

// Reserve records the stable paid intent before any send. Created is true only
// for the transaction that inserted the reservation.
func (s *Store) Reserve(ctx context.Context, g queue.Guarded, request batch.PaidRequest) (batch.PaidOperation, error) {
	jobKey, err := paidScope(g, request)
	if err != nil {
		return batch.PaidOperation{}, err
	}
	var operation batch.PaidOperation
	err = s.ownerTx(ctx, ownerOf(request.Unit.Key), false, func(tx pgx.Tx) error {
		if lockErr := lockPaidUnit(ctx, tx, request, jobKey); lockErr != nil {
			return lockErr
		}
		var reserveErr error
		operation, reserveErr = reservePaid(ctx, tx, request)
		return reserveErr
	})
	if err != nil {
		return batch.PaidOperation{}, err
	}
	return operation, nil
}

func paidScope(g queue.Guarded, request batch.PaidRequest) (string, error) {
	if err := g.Err(); err != nil {
		return "", err
	}
	key := request.Unit.Key
	if err := validOwner(g.Tenant(), ownerOf(key)); err != nil {
		return "", err
	}
	job, err := batch.NewJob(batch.Job{
		Kind: batch.KindProvider, OwnerID: key.OwnerID, Epoch: key.Epoch, SegmentID: key.SegmentID,
	})
	if err != nil || request.Service == "" || request.Operation != g.Operation(batch.StepSpeech) ||
		request.Operation != queue.OperationID(job.Key, batch.StepSpeech) {
		return "", ErrScope
	}
	return job.Key, nil
}

func lockPaidUnit(ctx context.Context, tx pgx.Tx, request batch.PaidRequest, jobKey string) error {
	key := request.Unit.Key
	var route rules.Route
	err := tx.QueryRow(ctx, `SELECT u.envelope->>'Route' FROM batch_units u
        JOIN batch_owners o USING (uid,engine_epoch)
        JOIN queue_jobs q ON q.uid=u.uid AND q.job_key=$5
        WHERE u.uid=$1 AND u.engine_epoch=$2 AND u.unit_id=$3 AND u.privacy_generation=$4
        AND u.privacy_generation >= o.erased_generation AND u.state IN ('pending','result_ready','committed')
        AND q.state='leased' AND q.lease_until > clock_timestamp() FOR UPDATE OF q`,
		key.OwnerID, key.Epoch, key.SegmentID, request.Unit.PrivacyGeneration, jobKey).Scan(&route)
	if errors.Is(err, pgx.ErrNoRows) {
		return queue.ErrLease
	}
	if err != nil {
		return fmt.Errorf("lock batch paid request: %w", err)
	}
	if route != rules.Provider {
		return ErrScope
	}
	return unitWriteFence(ctx, tx, key)
}

func reservePaid(ctx context.Context, tx pgx.Tx, request batch.PaidRequest) (batch.PaidOperation, error) {
	key := request.Unit.Key
	tag, err := tx.Exec(ctx, `INSERT INTO batch_paid_operations (uid,engine_epoch,unit_id,operation,vendor,state)
        VALUES ($1,$2,$3,$4,$5,'reserved') ON CONFLICT (uid,engine_epoch,operation) DO NOTHING`,
		key.OwnerID, key.Epoch, key.SegmentID, request.Operation, request.Service)
	if err != nil {
		return batch.PaidOperation{}, fmt.Errorf("reserve batch paid operation: %w", err)
	}
	if tag.RowsAffected() == 1 {
		return batch.PaidOperation{State: batch.PaidReserved, Created: true}, nil
	}
	return readPaid(ctx, tx, request)
}

func readPaid(ctx context.Context, tx pgx.Tx, request batch.PaidRequest) (batch.PaidOperation, error) {
	var operation batch.PaidOperation
	key := request.Unit.Key
	var unitID, service string
	err := tx.QueryRow(ctx, `SELECT unit_id,vendor,state,receipt FROM batch_paid_operations
        WHERE uid=$1 AND engine_epoch=$2 AND operation=$3`, key.OwnerID, key.Epoch, request.Operation).
		Scan(&unitID, &service, &operation.State, &operation.Receipt)
	if err != nil {
		return batch.PaidOperation{}, fmt.Errorf("read batch paid operation: %w", absent(err))
	}
	if unitID != key.SegmentID || service != request.Service {
		return batch.PaidOperation{}, ErrConflict
	}
	return operation, nil
}

// Settle records the terminal provider disposition. A repeated receipt is a no-op.
func (s *Store) Settle(ctx context.Context, g queue.Guarded, request batch.PaidRequest, operation batch.PaidOperation) error {
	jobKey, err := paidScope(g, request)
	if err != nil {
		return err
	}
	if !validPaidSettlement(request, operation) {
		return ErrScope
	}
	return s.ownerTx(ctx, ownerOf(request.Unit.Key), false, func(tx pgx.Tx) error {
		if err := lockPaidUnit(ctx, tx, request, jobKey); err != nil {
			return err
		}
		return settlePaid(ctx, tx, request, operation)
	})
}

func validPaidSettlement(request batch.PaidRequest, operation batch.PaidOperation) bool {
	switch operation.State {
	case batch.PaidReserved:
		return false
	case batch.PaidRefused:
		return operation.Receipt == nil
	case batch.PaidCommitted:
		return operation.Receipt != nil && operation.Receipt.Operation == request.Operation
	}
	return false
}

func settlePaid(ctx context.Context, tx pgx.Tx, request batch.PaidRequest, operation batch.PaidOperation) error {
	stored, err := readPaid(ctx, tx, request)
	if err != nil {
		return err
	}
	if stored.State != batch.PaidReserved {
		if stored.State == operation.State && (stored.Receipt == nil || sameReceipt(*stored.Receipt, *operation.Receipt)) {
			return nil
		}
		return ErrConflict
	}
	key := request.Unit.Key
	var receipt any
	if operation.Receipt != nil {
		receipt = *operation.Receipt
		if err = insertArtifact(ctx, tx, key, request.Unit.PrivacyGeneration, operation.Receipt.Object, "result"); err != nil {
			return err
		}
	}
	_, err = tx.Exec(ctx, `UPDATE batch_paid_operations SET state=$4,receipt=$5,settled_at=clock_timestamp()
        WHERE uid=$1 AND engine_epoch=$2 AND operation=$3 AND state='reserved'`,
		key.OwnerID, key.Epoch, request.Operation, operation.State, receipt)
	return err
}
