package batchstore

import (
	"context"
	"fmt"
	"slices"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Activate binds the exact ledger receipt and enqueues eligible siblings atomically.
func (s *Store) Activate(ctx context.Context, a queue.Admitting, receipt batch.AdmissionReceipt, jobs []queue.NewJob) error {
	if err := a.Err(); err != nil {
		return err
	}
	return s.activate(ctx, a.Tenant(), receipt, jobs)
}

// RecoverAdmission uses the same transition after a guarded ledger lookup.
func (s *Store) RecoverAdmission(ctx context.Context, g queue.Guarded, receipt batch.AdmissionReceipt, jobs []queue.NewJob) error {
	if err := g.Err(); err != nil {
		return err
	}
	return s.activate(ctx, g.Tenant(), receipt, jobs)
}

func (s *Store) activate(ctx context.Context, tenant string, receipt batch.AdmissionReceipt, jobs []queue.NewJob) error {
	auth := receipt.Authority
	if err := validOwner(tenant, auth.Owner); err != nil {
		return err
	}
	if auth.UploadID == "" || auth.ContentID == "" || receipt.Digest == "" || receipt.Accepted.IsZero() {
		return ErrScope
	}
	return s.ownerTx(ctx, auth.Owner, false, func(tx pgx.Tx) error {
		return s.activateUpload(ctx, tx, receipt, jobs)
	})
}

func (s *Store) activateUpload(ctx context.Context, tx pgx.Tx, receipt batch.AdmissionReceipt, jobs []queue.NewJob) error {
	auth := receipt.Authority
	var state, digest string
	var content *string
	var generation int64
	err := tx.QueryRow(ctx, `SELECT state,envelope_digest,content_id,privacy_generation FROM batch_uploads
        WHERE uid=$1 AND engine_epoch=$2 AND upload_id=$3`, auth.Owner.ID, auth.Owner.Epoch, auth.UploadID).
		Scan(&state, &digest, &content, &generation)
	if err != nil {
		return fmt.Errorf("read batch activation: %w", absent(err))
	}
	if generation != auth.PrivacyGeneration || digest != receipt.Digest || (content != nil && *content != auth.ContentID) {
		return ErrConflict
	}
	if content != nil {
		subjects, subjectErr := preparedSubjects(ctx, tx, auth.Owner, auth.UploadID)
		if subjectErr != nil {
			return subjectErr
		}
		if !slices.Equal(subjects, auth.ConversationIDs) {
			return ErrConflict
		}
	}
	decision, err := readPrepared(ctx, tx, auth.Owner, auth.UploadID)
	if err != nil {
		return err
	}
	if err = checkIntakeFence(ctx, tx, auth.Owner, generation, auth.UploadID, "", decision.Units); err != nil {
		return err
	}
	if err = checkSubjects(ctx, tx, auth.Owner, auth.UploadID, auth.ConversationIDs); err != nil {
		return err
	}
	if state == "admitted" {
		return nil
	}
	if err = s.enqueueSiblings(ctx, tx, auth, decision, jobs); err != nil {
		return err
	}
	_, err = tx.Exec(ctx, `WITH admitted AS (
        UPDATE batch_uploads SET state='admitted',content_id=$4,accepted_at=$5
        WHERE uid=$1 AND engine_epoch=$2 AND upload_id=$3 RETURNING upload_id
    )
    UPDATE batch_units SET state=initial_state,result=initial_result,
        ready_at=CASE WHEN initial_state='result_ready' THEN clock_timestamp() END
    WHERE uid=$1 AND engine_epoch=$2 AND upload_id IN (SELECT upload_id FROM admitted)`,
		auth.Owner.ID, auth.Owner.Epoch, auth.UploadID, auth.ContentID, receipt.Accepted)
	return err
}

func (s *Store) enqueueSiblings(ctx context.Context, tx pgx.Tx, auth batch.Authority, decision rules.AdmissionDecision, jobs []queue.NewJob) error {
	expected := make(map[string]rules.AdmissionUnit, len(decision.Units))
	for _, item := range decision.Units {
		if item.State != rules.Held {
			expected[item.Unit.Key.SegmentID] = item
		}
	}
	if len(jobs) != len(expected) {
		return ErrScope
	}
	runnable := make([]queue.NewJob, 0, len(jobs))
	for _, job := range jobs {
		item, ok := expected[job.Subject]
		if !ok || job.Tenant != auth.Owner.ID {
			return ErrScope
		}
		if err := validateSiblingJob(item, job); err != nil {
			return err
		}
		delete(expected, job.Subject)
		job.Initializing = false
		runnable = append(runnable, job)
	}
	if len(runnable) == 0 {
		return nil
	}
	if s.queue == nil {
		return ErrQueueWiring
	}
	return s.queue.EnqueueBatchTx(ctx, tx, auth.Owner.ID, runnable)
}

func validateSiblingJob(item rules.AdmissionUnit, job queue.NewJob) error {
	unit := item.Unit
	kind := computeKind(unit)
	if item.State == rules.ResultReady {
		kind = batch.KindCommit
	}
	decoded, err := batch.DecodeJob(queue.Job{
		Tenant: job.Tenant, Kind: job.Kind, Subject: job.Subject, Meta: job.Meta, Format: job.Format,
	})
	if err != nil || decoded.Kind != kind || decoded.Epoch != unit.Key.Epoch || decoded.UploadID != unit.UploadID {
		return ErrScope
	}
	canonical, err := batch.NewJob(decoded)
	if err != nil || canonical.Key != job.Key || canonical.Step != job.Step || job.Gated || job.OrderKey != nil {
		return ErrScope
	}
	if item.Result != nil && (decoded.CommitReceipt == nil || !sameReceipt(*decoded.CommitReceipt, *item.Result)) {
		return ErrConflict
	}
	return nil
}
