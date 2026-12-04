package batchstore

import (
	"context"
	"errors"
	"fmt"
	"reflect"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type projectionSettlement struct {
	State      rules.ProjectionState
	HoldReason string
	Parts      []rules.ProjectionPart
}

// LoadProjection reads the committed entry, frozen binding and cursor under
// the owner lock. It never reads result bytes or includes them in a queue row.
func (s *Store) LoadProjection(ctx context.Context, g queue.Guarded, key batch.UnitKey) (batch.ProjectionSnapshot, error) {
	if err := g.Err(); err != nil {
		return batch.ProjectionSnapshot{}, err
	}
	owner := ownerOf(key)
	if err := validOwner(g.Tenant(), owner); err != nil {
		return batch.ProjectionSnapshot{}, err
	}
	var snapshot batch.ProjectionSnapshot
	err := s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		var err error
		snapshot, err = readProjection(ctx, tx, key)
		return err
	})
	return snapshot, err
}

func readProjection(ctx context.Context, tx pgx.Tx, key batch.UnitKey) (batch.ProjectionSnapshot, error) {
	var snapshot batch.ProjectionSnapshot
	var stored *projectionSettlement
	owner := ownerOf(key)
	entry := &snapshot.Input.Entry
	auth := &snapshot.Authority
	var envelope *batch.Upload
	err := tx.QueryRow(ctx, `SELECT u.envelope,u.capture_at_s,u.log_sequence,u.previous_unit,u.late_capture,u.committed_at,u.result,
        u.conversation_ids,i.projection_envelope,i.content_id,u.projection_settlement
        FROM batch_units u JOIN batch_uploads i USING(uid,engine_epoch,upload_id)
        WHERE u.uid=$1 AND u.engine_epoch=$2 AND u.unit_id=$3 AND u.state='committed'`,
		key.OwnerID, key.Epoch, key.SegmentID).Scan(&snapshot.Unit, &entry.Position.CaptureAt, &entry.Sequence, &entry.Previous,
		&entry.Late, &entry.CommitAt, &entry.Result, &auth.ConversationIDs, &envelope, &auth.ContentID, &stored)
	if err != nil {
		return snapshot, fmt.Errorf("read batch projection: %w", absent(err))
	}
	entry.Unit, entry.Position.SegmentID = key, key.SegmentID
	snapshot.Unit.Position = entry.Position
	auth.Owner, auth.UploadID, auth.PrivacyGeneration = owner, snapshot.Unit.UploadID, snapshot.Unit.PrivacyGeneration
	if envelope == nil {
		return snapshot, batch.ErrProjectionInvariant
	}
	snapshot.Upload = *envelope
	snapshot.Upload.OwnerID, snapshot.Upload.Epoch, snapshot.Upload.UploadID = owner.ID, owner.Epoch, auth.UploadID
	snapshot.Upload.ContentID, snapshot.Upload.PrivacyGeneration = auth.ContentID, auth.PrivacyGeneration
	snapshot.Input.Head, err = readHead(ctx, tx, owner)
	if err != nil {
		return snapshot, err
	}
	snapshot.Input.Now, err = databaseNow(ctx, tx)
	if err != nil {
		return snapshot, err
	}
	loadProjectionSettlement(&snapshot.Input, stored)
	if err = unitWriteFence(ctx, tx, key); errors.Is(err, queue.ErrErased) {
		loadProjectionSettlement(&snapshot.Input, &projectionSettlement{State: rules.ProjectionFenced})
		err = nil
	}
	return snapshot, err
}

func loadProjectionSettlement(in *rules.ProjectionInput, stored *projectionSettlement) {
	in.State, in.HoldReason, in.AppliedParts, in.PlannedPartIDs = rules.ProjectionPending, "", nil, nil
	if stored == nil {
		return
	}
	in.State, in.HoldReason, in.AppliedParts = stored.State, stored.HoldReason, stored.Parts
	for _, part := range stored.Parts {
		in.PlannedPartIDs = append(in.PlannedPartIDs, part.ID)
	}
}

// SettleProjection records reference-only receipts and advances the predecessor
// cursor atomically. An identical replay recovers after a lost queue acknowledgement.
func (s *Store) SettleProjection(ctx context.Context, g queue.Guarded, key batch.UnitKey, sequence int64, receipts []batch.EffectReceipt, decision rules.ProjectionDecision) error {
	if err := g.Err(); err != nil {
		return err
	}
	owner := ownerOf(key)
	if err := validOwner(g.Tenant(), owner); err != nil {
		return err
	}
	job, err := batch.NewJob(batch.Job{Kind: batch.KindProject, OwnerID: key.OwnerID, Epoch: key.Epoch, SegmentID: key.SegmentID, LogSequence: sequence})
	if err != nil || g.Operation(batch.StepSettled) != queue.OperationID(job.Key, batch.StepSettled) {
		return ErrScope
	}
	return s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		var active bool
		if err := tx.QueryRow(ctx, `SELECT true FROM queue_jobs WHERE uid=$1 AND job_key=$2
            AND state='leased' AND lease_until>clock_timestamp() FOR UPDATE`, owner.ID, job.Key).Scan(&active); err != nil {
			if errors.Is(err, pgx.ErrNoRows) {
				return queue.ErrLease
			}
			return err
		}
		return settleProjection(ctx, tx, key, sequence, receipts, decision)
	})
}

func settleProjection(ctx context.Context, tx pgx.Tx, key batch.UnitKey, sequence int64, receipts []batch.EffectReceipt, decision rules.ProjectionDecision) error {
	snapshot, err := readProjection(ctx, tx, key)
	if err != nil {
		return err
	}
	in := snapshot.Input
	if in.Entry.Sequence != sequence || !decision.Advance || len(decision.ApplyPartIDs) != 0 {
		return ErrConflict
	}
	settlement, err := projectionParts(snapshot, decision, receipts)
	if err != nil {
		return err
	}
	if in.Head.ProjectedSequence >= sequence {
		if in.State == settlement.State && in.HoldReason == settlement.HoldReason && reflect.DeepEqual(in.AppliedParts, settlement.Parts) {
			return nil
		}
		return ErrConflict
	}
	if in.Head.ProjectedSequence != sequence-1 {
		return queue.ErrDeferred
	}
	if _, err = tx.Exec(ctx, `UPDATE batch_units SET projection_settlement=$4
        WHERE uid=$1 AND engine_epoch=$2 AND unit_id=$3`, key.OwnerID, key.Epoch, key.SegmentID, settlement); err != nil {
		return err
	}
	_, err = tx.Exec(ctx, `UPDATE batch_owners SET projected_sequence=$3
        WHERE uid=$1 AND engine_epoch=$2`, key.OwnerID, key.Epoch, sequence)
	return err
}

func projectionParts(snapshot batch.ProjectionSnapshot, decision rules.ProjectionDecision, receipts []batch.EffectReceipt) (projectionSettlement, error) {
	out := projectionSettlement{State: decision.State, HoldReason: decision.HoldReason}
	if (snapshot.Input.State == rules.ProjectionFenced) != (out.State == rules.ProjectionFenced) {
		return out, queue.ErrErased
	}
	switch out.State {
	case rules.ProjectionPending:
		return out, ErrConflict
	case rules.ProjectionFenced:
		if len(receipts) != 0 || out.HoldReason != "" {
			return out, ErrConflict
		}
	case rules.ProjectionHeld:
		if out.HoldReason == "" {
			return out, ErrConflict
		}
	case rules.ProjectionProjected:
		if len(receipts) == 0 || out.HoldReason != "" {
			return out, ErrConflict
		}
	default:
		return out, ErrConflict
	}
	if len(receipts) > 128 {
		return out, ErrConflict
	}
	seen := make(map[string]bool, len(receipts))
	for _, r := range receipts {
		id, auth := r.ID, snapshot.Authority
		if id.SegmentID != snapshot.Unit.Key.SegmentID || id.Authority.Owner != auth.Owner ||
			id.Authority.UploadID != auth.UploadID || id.Authority.ContentID != auth.ContentID ||
			id.Authority.PrivacyGeneration != auth.PrivacyGeneration || id.PartID == "" || seen[id.PartID] || r.Digest == "" {
			return out, ErrConflict
		}
		seen[id.PartID] = true
		out.Parts = append(out.Parts, rules.ProjectionPart{
			ID: id.PartID, Digest: r.Digest, ConversationID: r.ConversationID, SpeechSeconds: r.SpeechSeconds,
		})
	}
	return out, nil
}
